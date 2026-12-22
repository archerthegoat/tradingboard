"""TB-S2 regression & contract tests: 17-theme universe, collision guards, momentum isolation,
EDGAR dei cover-page share parsing, 25:1/50:1 split basis, basket-v2 Capped-CW synthesis, and
tiered non-blocking daily flow capture.

All custom test fixtures use 100% synthetic tickers and offline temporary SQLite databases.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.actions import refresh
from app.actions.watchlist import ensure_fixed
from app.data import baskets as data_baskets
from app.data import edgar, longbridge, store
from app.data.fmp import Holding
from app.db import connect
from app.deps import get_now
from app.domain import baskets as domain_baskets
from app.domain import edgar_facts as ef
from app.domain import momentum_tags
from app.domain import share_basis as sb
from app.domain.bars import Bar
from app.main import app
from app.screens import events as events_screen
from app.screens import memo
from app.screens import momentum as momentum_screen
from app.universe import (
    BASKET_LABELS,
    BASKET_MEMBERS,
    BASKET_PURITY_NOTES,
    CLUSTER_LABELS,
    CORE_INDEX_FLOW_ETFS,
    EVENT_TARGET_SYMBOLS,
    INDUSTRY_PROXY_MEMBERS,
    INITIAL_WATCH,
    MOMENTUM_THEMES,
    RETIRED_THEME_ETFS,
    SECTOR_ETFS,
    SECTOR_GROUPS,
    THEME_CLUSTERS,
    THEMES,
    TRACKED,
    XL,
)

NOW = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)
DATA_DIR = Path(__file__).resolve().parents[1] / "app" / "data"


def _trading_days(n: int, start: str = "2026-06-01") -> list[str]:
    cur = date.fromisoformat(start)
    out: list[str] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _bars(days: list[str], closes: list[float], volume: float = 1_000_000.0) -> list[Bar]:
    return [Bar(d, c, c * 1.01, c * 0.99, c, volume) for d, c in zip(days, closes, strict=True)]


def _fact(
    symbol: str,
    concept: str,
    *,
    value: float,
    filed: str,
    end_date: str,
    start_date: str = "",
    unit: str = "shares",
    taxonomy: str = "us-gaap",
    form: str = "10-Q",
    accn: str = "0001-26-000001",
) -> ef.FinancialFact:
    return ef.FinancialFact(
        symbol=symbol,
        cik="0000000001",
        taxonomy=taxonomy,
        concept=concept,
        start_date=start_date,
        end_date=end_date,
        value=value,
        unit=unit,
        form=form,
        accn=accn,
        filed=filed,
    )


# ---------------------------------------------------------------------------
# 1. Universe 17-theme structure, collision guards, and retired ETFs
# ---------------------------------------------------------------------------


def test_universe_17_themes_clusters_and_global_collision_guards():
    assert len(THEMES) == 18
    assert len(set(THEMES)) == 18
    assert set(THEME_CLUSTERS) == set(THEMES)
    assert set(THEME_CLUSTERS.values()) == set(CLUSTER_LABELS)

    # Defensive GICS ETFs live exclusively in XL (no duplication in THEMES or MOMENTUM_THEMES).
    assert {"XLP", "XLV", "XLU"}.issubset(XL)
    assert not ({"XLP", "XLV", "XLU"} & set(THEMES))
    assert len(SECTOR_ETFS) == len(set(SECTOR_ETFS))
    assert not (set(MOMENTUM_THEMES) & set(XL))
    assert len(MOMENTUM_THEMES) == 18

    # SECTOR_GROUPS preserves backward-compatible tab order in TB-S2.
    assert [key for key, _, _ in SECTOR_GROUPS] == ["xl", "themes", "styles"]

    # Retired theme ETFs remain tracked and addressable for historical event studies.
    assert RETIRED_THEME_ETFS == ("SKYY", "DTCR", "GRID")
    tracked_syms = {sym for sym, _, _ in TRACKED}
    assert set(RETIRED_THEME_ETFS).issubset(tracked_syms)
    assert set(RETIRED_THEME_ETFS).issubset(EVENT_TARGET_SYMBOLS)
    assert {"CYBERSEC", "RETAIL"}.issubset(EVENT_TARGET_SYMBOLS)
    catalog_keys = {item.key for item in events_screen.catalog_items()}
    for retired in RETIRED_THEME_ETFS:
        assert f"SECTOR_REL_1M:{retired}" in catalog_keys

    # All v3.1+ custom basket keys use 6+ chars and cannot match real US tickers.
    new_baskets = ("AIPOWER", "QUANTUM", "ORBITAL", "ROBOTICS", "FINTECH", "DEFENSE_TECH")
    for key in new_baskets:
        assert key in BASKET_MEMBERS
        assert key in BASKET_LABELS
        assert len(key) >= 6
        assert longbridge.US_SYMBOL.match(key) is None
    assert "FINTECH" in BASKET_PURITY_NOTES
    assert "MEM" in BASKET_PURITY_NOTES

    # Global collision guard: zero custom basket key may collide with any real constituent or ETF.
    spx = set(json.loads((DATA_DIR / "spx_members.json").read_text(encoding="utf-8")))
    basket_member_pool = {m for members in BASKET_MEMBERS.values() for m in members}
    proxy_member_pool = {m for members in INDUSTRY_PROXY_MEMBERS.values() for m in members}
    watch_syms = {sym for sym, _, _ in INITIAL_WATCH}
    real_universe = spx | basket_member_pool | proxy_member_pool | tracked_syms | watch_syms
    assert not (set(BASKET_MEMBERS) & real_universe)

    # GICS map covers 100% of momentum universe, while events SPX sector map stays strictly SPX.
    spx_sectors = json.loads((DATA_DIR / "spx_sectors.json").read_text(encoding="utf-8"))
    full_mom_universe = set(momentum_tags.build_universe(sorted(spx), BASKET_MEMBERS))
    assert full_mom_universe.issubset(spx_sectors)
    events_xl_map = events_screen._spx_sector_members_map()
    events_xl_members = {sym for members in events_xl_map.values() for sym in members}
    assert events_xl_members.issubset(spx)


# ---------------------------------------------------------------------------
# 2. Momentum strong_themes isolation for XLP/XLV/XLU
# ---------------------------------------------------------------------------


def test_momentum_strong_themes_excludes_defensive_xl_etfs(tmp_path, monkeypatch):
    db_path = tmp_path / "mom-isolation.sqlite"
    days = _trading_days(280, start="2025-07-01")
    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_instrument(conn, "XLP", "etf", "必选消费")
        store.upsert_instrument(conn, "SMH", "etf", "半导体")
        store.upsert_instrument(conn, "STOCK_DEF", "stock", "Synth Def")
        store.upsert_bars(
            conn, "SPY", _bars(days, [100.0 + 0.05 * i for i in range(280)]), "syn", "t"
        )
        # Make XLP strongly outperform SPY while SMH also outperforms SPY.
        store.upsert_bars(
            conn,
            "XLP",
            _bars(
                days, [100.0 + 0.05 * i for i in range(240)] + [120.0 + 1.0 * i for i in range(40)]
            ),
            "syn",
            "t",
        )
        store.upsert_bars(
            conn,
            "SMH",
            _bars(
                days, [100.0 + 0.05 * i for i in range(240)] + [115.0 + 0.8 * i for i in range(40)]
            ),
            "syn",
            "t",
        )
        store.upsert_bars(
            conn,
            "STOCK_DEF",
            _bars(days, [50.0 + 0.25 * i for i in range(280)]),
            "syn",
            "t",
        )
        store.replace_holdings(
            conn, "XLP", [Holding("STOCK_DEF", "Synth Def", 12.0, days[-1])], "t"
        )
        store.replace_holdings(conn, "SMH", [Holding("STOCK_DEF", "Synth Def", 8.0, days[-1])], "t")
        conn.commit()

        monkeypatch.setattr(momentum_screen, "_spx_members", lambda: ["STOCK_DEF"])
        monkeypatch.setattr(momentum_screen, "_spx_sectors", lambda: {"STOCK_DEF": "XLP"})
        monkeypatch.setattr(momentum_screen, "BASKET_MEMBERS", {})
        memo.clear()

        screen = momentum_screen.read_momentum(conn, NOW)
        assert "XLP" in [t.symbol for t in screen.strong_xl]
        assert "XLP" not in [t.symbol for t in screen.strong_themes]
        assert "SMH" in [t.symbol for t in screen.strong_themes]

        option_pairs = [(opt.group, opt.symbol) for opt in screen.sector_options]
        assert len(option_pairs) == len(set(option_pairs))
        assert ("xl", "XLP") in option_pairs
        assert ("themes", "XLP") not in option_pairs
    finally:
        conn.close()

    # Defensive dedup inside domain/momentum_tags even if a caller passes overlapping groups.
    tags = momentum_tags.assign_tags(
        ["STOCK_DEF"],
        ["XLP"],
        ["XLP", "SMH"],
        {"XLP": [("STOCK_DEF", 10.0)]},
        {"XLP": [("STOCK_DEF", 10.0)], "SMH": [("STOCK_DEF", 8.0)]},
        {},
        {"XLP"},
        {"XLP", "SMH"},
        gics_sectors={"STOCK_DEF": "XLP"},
    )
    assert tags["STOCK_DEF"].strong_sectors == ("XLP", "SMH")


# ---------------------------------------------------------------------------
# 3. EDGAR dei cover-page share parsing & multi-class PK collapse guard
# ---------------------------------------------------------------------------


def test_edgar_parse_company_facts_ingests_dei_and_drops_multiclass_buckets():
    assert ef.COVER_PAGE_SHARES_CONCEPT in ef.CURATED_CONCEPTS
    assert ef.COVER_PAGE_SHARES_CONCEPT in ef.DEI_CONCEPTS

    payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2026-01-01",
                                "end": "2026-03-31",
                                "val": 500_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000010",
                                "filed": "2026-05-01",
                            }
                        ]
                    }
                }
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            # Single-class clean bucket (exact duplicate collapses to 1 row).
                            {
                                "end": "2026-04-25",
                                "val": 120_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000010",
                                "filed": "2026-05-01",
                            },
                            {
                                "end": "2026-04-25",
                                "val": 120_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000010",
                                "filed": "2026-05-01",
                            },
                            # Multi-class bucket (>1 distinct value on same end/accn) -> DROP ALL!
                            {
                                "end": "2026-07-25",
                                "val": 100_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000020",
                                "filed": "2026-08-01",
                            },
                            {
                                "end": "2026-07-25",
                                "val": 50_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000020",
                                "filed": "2026-08-01",
                            },
                            # Multi-class with 0 + positive value -> DROP ALL!
                            {
                                "end": "2026-08-25",
                                "val": 0,
                                "form": "10-Q",
                                "accn": "0001-26-000025",
                                "filed": "2026-09-01",
                            },
                            {
                                "end": "2026-08-25",
                                "val": 80_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000025",
                                "filed": "2026-09-01",
                            },
                            # Malformed future end_date > filed -> DROP!
                            {
                                "end": "2026-10-15",
                                "val": 125_000_000,
                                "form": "10-Q",
                                "accn": "0001-26-000030",
                                "filed": "2026-10-01",
                            },
                        ]
                    }
                }
            },
        }
    }

    parsed = edgar.parse_company_facts("STOCK_SYN", "1234", payload)
    dei_rows = [f for f in parsed if f.taxonomy == "dei"]
    assert len(dei_rows) == 1
    row = dei_rows[0]
    assert row.concept == ef.COVER_PAGE_SHARES_CONCEPT
    assert row.start_date == ""
    assert row.end_date == "2026-04-25"
    assert row.accn == "0001-26-000010"
    assert row.unit == "shares"
    assert row.value == pytest.approx(120_000_000.0)


# ---------------------------------------------------------------------------
# 4. Extended classic splits (25:1, 30:1, 40:1, 50:1) at strict 1% tolerance
# ---------------------------------------------------------------------------


def test_share_basis_snaps_25_to_1_and_50_to_1_at_strict_1pct_tolerance():
    for ratio_num in (25, 30, 40, 50):
        assert sb.snap_clean_fraction(float(ratio_num)) == (ratio_num, 1)
        assert sb.snap_clean_fraction(ratio_num * 1.008) == (ratio_num, 1)
        assert sb.snap_clean_fraction(1.0 / ratio_num) == (1, ratio_num)
        # Strict 1% tolerance (must reject 1.5% drift).
        assert sb.snap_clean_fraction(ratio_num * 1.015) is None
    # Non-classic high multiples stay rejected.
    assert sb.snap_clean_fraction(27.0) is None
    assert sb.snap_clean_fraction(35.0) is None
    # Explicit lower max_term bound still respected.
    assert sb.snap_clean_fraction(25.0, max_term=10) is None

    # End-to-end ASC 260 restatement for a synthetic 50:1 split with EPS confirmation.
    facts = [
        _fact(
            "STOCK_SPLIT50",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=28_000_000.0,
            start_date="2024-01-01",
            end_date="2024-03-31",
            filed="2024-05-01",
            accn="accn-pre",
        ),
        _fact(
            "STOCK_SPLIT50",
            "EarningsPerShareDiluted",
            value=13.00,
            start_date="2024-01-01",
            end_date="2024-03-31",
            filed="2024-05-01",
            unit="USD/shares",
            accn="accn-pre",
        ),
        _fact(
            "STOCK_SPLIT50",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=1_400_000_000.0,
            start_date="2024-01-01",
            end_date="2024-03-31",
            filed="2025-05-01",
            accn="accn-post",
        ),
        _fact(
            "STOCK_SPLIT50",
            "EarningsPerShareDiluted",
            value=0.26,
            start_date="2024-01-01",
            end_date="2024-03-31",
            filed="2025-05-01",
            unit="USD/shares",
            accn="accn-post",
        ),
    ]
    report = sb.infer_share_basis(facts, latest_bar_date="2025-05-01")
    assert report.status == "verified"
    assert report.conflict_cutoff_filed is None
    assert len(report.events) == 1
    assert report.events[0].ratio_label == "50:1"
    assert sb.factor_for_filing("2024-05-01", report.events) == pytest.approx(50.0)


# ---------------------------------------------------------------------------
# 5. Pure-domain daily_pit_mcap_series
# ---------------------------------------------------------------------------


def test_daily_pit_mcap_series_pit_isolation_cover_priority_and_split_alignment():
    days = ["2026-04-30", "2026-05-01", "2026-05-04", "2026-08-03"]
    bars = _bars(days, [10.0, 10.0, 12.0, 15.0])
    facts = [
        # Diluted Q1 shares filed 2026-05-01: 100M
        _fact(
            "STOCK_SYN",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=100_000_000.0,
            start_date="2026-01-01",
            end_date="2026-03-31",
            filed="2026-05-01",
            accn="accn-q1",
        ),
        # Unambiguous cover-page shares filed 2026-05-01: 105M (preferred over diluted!)
        _fact(
            "STOCK_SYN",
            ef.COVER_PAGE_SHARES_CONCEPT,
            value=105_000_000.0,
            end_date="2026-04-25",
            filed="2026-05-01",
            taxonomy="dei",
            accn="accn-q1",
        ),
        # Q2 filed 2026-08-03: ambiguous multi-class cover page -> fall back to Q2 diluted 130M.
        _fact(
            "STOCK_SYN",
            ef.COVER_PAGE_SHARES_CONCEPT,
            value=90_000_000.0,
            end_date="2026-07-28",
            filed="2026-08-03",
            taxonomy="dei",
            accn="accn-q2",
        ),
        _fact(
            "STOCK_SYN",
            ef.COVER_PAGE_SHARES_CONCEPT,
            value=40_000_000.0,
            end_date="2026-07-28",
            filed="2026-08-03",
            taxonomy="dei",
            accn="accn-q2",
        ),
        _fact(
            "STOCK_SYN",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=130_000_000.0,
            start_date="2026-04-01",
            end_date="2026-06-30",
            filed="2026-08-03",
            accn="accn-q2",
        ),
    ]

    mcaps = domain_baskets.daily_pit_mcap_series(bars, facts)
    # 2026-04-30 is strictly before filed=2026-05-01 -> omitted (zero lookahead).
    assert "2026-04-30" not in mcaps
    # 2026-05-01 & 2026-05-04 use cover-page 105M.
    assert mcaps["2026-05-01"] == pytest.approx(10.0 * 105_000_000.0)
    assert mcaps["2026-05-04"] == pytest.approx(12.0 * 105_000_000.0)
    # 2026-08-03 has multi-class ambiguous cover-page -> fail-closed fallback to Q2 diluted 130M.
    assert mcaps["2026-08-03"] == pytest.approx(15.0 * 130_000_000.0)

    # Strict as_of truncation: adding future filing never mutates past dates.
    cut_mcaps = domain_baskets.daily_pit_mcap_series(bars, facts, as_of="2026-05-04")
    assert set(cut_mcaps) == {"2026-05-01", "2026-05-04"}
    assert cut_mcaps["2026-05-04"] == pytest.approx(mcaps["2026-05-04"])

    # Conflict report blocks all output fail-closed.
    conflict = sb.ShareBasisReport("conflict", (), "2026-08-03", ("conflict",), "2026-08-03")
    assert domain_baskets.daily_pit_mcap_series(bars, facts, basis=conflict) == {}


# ---------------------------------------------------------------------------
# 6. data/baskets.py basket-v2 Capped-CW, whole-series fallback, & drawer
# ---------------------------------------------------------------------------


def test_data_baskets_capped_cw_materialization_and_whole_series_fallback(tmp_path, monkeypatch):
    days = _trading_days(30, start="2026-09-01")
    # 3 synthetic members: MEGA (100x cap), MID (10x), MICRO (1x, spikes +40% on final day).
    bars_map = {
        "SYN_MEGA": _bars(days, [100.0] * 30),
        "SYN_MID": _bars(days, [50.0] * 30),
        "SYN_MICRO": _bars(days, [10.0] * 29 + [14.0]),
    }
    facts_map = {
        "SYN_MEGA": [
            _fact(
                "SYN_MEGA",
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=1_000_000_000.0,
                end_date="2026-08-15",
                filed="2026-08-20",
                taxonomy="dei",
                accn="a-mega",
            )
        ],
        "SYN_MID": [
            _fact(
                "SYN_MID",
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=200_000_000.0,
                end_date="2026-08-15",
                filed="2026-08-20",
                taxonomy="dei",
                accn="a-mid",
            )
        ],
        "SYN_MICRO": [
            _fact(
                "SYN_MICRO",
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=100_000_000.0,
                end_date="2026-08-15",
                filed="2026-08-20",
                taxonomy="dei",
                accn="a-micro",
            )
        ],
    }

    built = data_baskets.build_basket_series(
        "SYN_BASKET",
        ("SYN_MEGA", "SYN_MID", "SYN_MICRO"),
        bars_map,
        facts_map,
    )
    assert built.weighting_mode == "capped_cw"
    assert len(built.bars) == 30
    # Cap for N=3 is 2/3 = 66.67%; MICRO weight is ~3.03% (NOT 33.3% equal weight!).
    assert built.latest_weights["SYN_MEGA"] == pytest.approx(2.0 / 3.0, rel=1e-4)
    assert built.latest_weights["SYN_MICRO"] < 0.04
    # Final-day basket jump is ~1.2% (damped by Capped-CW), vs +13.3% under equal weight!
    last_ret_pct = (built.bars[-1].close / built.bars[-2].close - 1.0) * 100.0
    assert 0.5 < last_ret_pct < 2.0

    # Recent coverage gap leaving only 5 bars (< MIN_CAPPED_CW_BARS=22) out of 30 ->
    # MUST fall back at the whole-series level to equal_weight_fallback (never stitch CW+EW!).
    gapped_facts = {
        sym: [
            _fact(
                sym,
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=facts[0].value,
                end_date=days[-6],
                filed=days[-5],
                taxonomy="dei",
                accn=f"late-{sym}",
            )
        ]
        for sym, facts in facts_map.items()
    }
    fallback = data_baskets.build_basket_series(
        "SYN_BASKET",
        ("SYN_MEGA", "SYN_MID", "SYN_MICRO"),
        bars_map,
        gapped_facts,
    )
    assert fallback.weighting_mode == "equal_weight_fallback"
    assert len(fallback.bars) == 30
    ew_last_ret_pct = (fallback.bars[-1].close / fallback.bars[-2].close - 1.0) * 100.0
    assert ew_last_ret_pct == pytest.approx(40.0 / 3.0, rel=1e-3)

    # When 1 of 3 members lags by 1 bar, both EW intersection and Capped-CW end at days[-2],
    # so Capped-CW stays active through days[-2].
    lagged_bars = dict(bars_map)
    lagged_bars["SYN_MICRO"] = bars_map["SYN_MICRO"][:-1]
    lagged3 = data_baskets.build_basket_series(
        "SYN_BASKET",
        ("SYN_MEGA", "SYN_MID", "SYN_MICRO"),
        lagged_bars,
        facts_map,
    )
    assert lagged3.weighting_mode == "capped_cw"
    assert lagged3.bars[-1].date == days[-2]

    # When all 3 members have bars through days[-1] (so EW reaches days[-1]), but SYN_MICRO's
    # SEC shares go stale (>210d) on prior session days[-2] (used for MCap(t-1)), Capped-CW
    # drops to 2/3 (<70%) on days[-1] and lags EW -> falls back whole-series to equal_weight.
    stale_micro_end = (date.fromisoformat(days[-2]) - timedelta(days=211)).isoformat()
    stale_micro_filed = (date.fromisoformat(days[-2]) - timedelta(days=205)).isoformat()
    stale_facts = {
        **facts_map,
        "SYN_MICRO": [
            _fact(
                "SYN_MICRO",
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=100_000_000.0,
                end_date=stale_micro_end,
                filed=stale_micro_filed,
                taxonomy="dei",
                accn="a-micro-stale",
            )
        ],
    }
    stale3 = data_baskets.build_basket_series(
        "SYN_BASKET",
        ("SYN_MEGA", "SYN_MID", "SYN_MICRO"),
        bars_map,
        stale_facts,
    )
    assert stale3.weighting_mode == "equal_weight_fallback"
    assert stale3.bars[-1].date == days[-1]

    # With 4 members and 1 lagging by 1 bar (3/4 = 75% >= 70%), Capped-CW stays active & fresher
    # than the EW date intersection (`days[-1] > days[-2]`)!
    bars4 = {**lagged_bars, "SYN_FOURTH": _bars(days, [40.0] * 30)}
    facts4 = {
        **facts_map,
        "SYN_FOURTH": [
            _fact(
                "SYN_FOURTH",
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=150_000_000.0,
                end_date="2026-08-15",
                filed="2026-08-20",
                taxonomy="dei",
                accn="a-4",
            )
        ],
    }
    fresher4 = data_baskets.build_basket_series(
        "SYN_BASKET",
        ("SYN_MEGA", "SYN_MID", "SYN_FOURTH", "SYN_MICRO"),
        bars4,
        facts4,
    )
    assert fresher4.weighting_mode == "capped_cw"
    assert fresher4.bars[-1].date == days[-1]
    assert fresher4.excluded_symbols == ("SYN_MICRO",)

    # End-to-end DB materialize_baskets + GET /api/screens/sector?symbol=FINTECH purity note.
    from app.universe import BASKET_ALL_MEMBERS

    db_path = tmp_path / "basket-v2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(conn, "SPY", _bars(days, [100.0] * 30), "syn", "t")
        for idx, sym in enumerate(BASKET_MEMBERS["FINTECH"]):
            store.upsert_instrument(conn, sym, "stock", f"Fintech {idx}")
            store.upsert_bars(conn, sym, _bars(days, [100.0 + idx] * 30), "syn", "t")
            store.upsert_financial_facts(
                conn,
                [
                    _fact(
                        sym,
                        ef.COVER_PAGE_SHARES_CONCEPT,
                        value=(15.0 - idx) * 100_000_000.0,
                        end_date="2026-08-15",
                        filed="2026-08-20",
                        taxonomy="dei",
                        accn=f"fin-{idx}",
                    )
                ],
            )
        conn.commit()

        updated = data_baskets.materialize_baskets(conn, "2026-12-01T22:00:00+00:00")
        assert updated == 1
        # Idempotent second run returns 0.
        assert data_baskets.materialize_baskets(conn, "2026-12-01T22:05:00+00:00") == 0
        src = conn.execute(
            "SELECT source FROM daily_bars WHERE symbol = 'FINTECH' ORDER BY date DESC LIMIT 1"
        ).fetchone()[0]
        assert src == data_baskets.BASKET_V2_SOURCE
        stored_h = data_baskets.get_basket_constituents(conn, "FINTECH")
        assert store.get_holdings(conn, "FINTECH") == []
        assert store.instrument(conn, "FINTECH")["kind"] == "basket"
        assert len(stored_h) == len(BASKET_ALL_MEMBERS["FINTECH"])
        assert sum(float(h["weight"]) for h in stored_h) == pytest.approx(100.0, abs=0.05)
        index_rows = [h for h in stored_h if str(h["role"]) != "ecosystem_giant"]
        giant_rows = [h for h in stored_h if str(h["role"]) == "ecosystem_giant"]
        assert float(index_rows[0]["weight"]) > float(index_rows[-1]["weight"])
        assert all(float(h["weight"]) == 0.0 for h in giant_rows)
    finally:
        conn.close()

    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            res = client.get("/api/screens/sector", params={"symbol": "FINTECH"})
            assert res.status_code == 200
            detail = res.json()
            assert detail["holdings_note"] == BASKET_PURITY_NOTES["FINTECH"]
            weights = [h["weight"] for h in detail["holdings"]]
            assert weights == sorted(weights, reverse=True)
            assert weights[0] > weights[-1]
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 7. Tiered daily_flow_plan, canonical dedup, hard tail cap, non-blocking tail
# ---------------------------------------------------------------------------


def test_daily_flow_plan_tiers_canonical_dedup_cap_and_non_blocking_tail(tmp_path):
    conn = connect(tmp_path / "flows.sqlite")
    try:
        ensure_fixed(conn, NOW)
        stamp = NOW.isoformat(timespec="seconds")
        store.upsert_instrument(conn, "BRK.B", "stock", "Synth Berkshire Dot")
        store.insert_watchlist(conn, "BRK.B", "watch", False, stamp)
        store.upsert_instrument(conn, "YCA.L", "stock", "Synth London")
        store.insert_watchlist(conn, "YCA.L", "watch", False, stamp)

        # Seed 12 holdings for SSGA XLK: top 10 include BRK-B (duplicating BRK.B) + foreign SKHY.KS.
        xlk_holdings = [
            Holding("BRK-B", "Synth Berkshire Dash", 20.0, "2026-12-01"),
            Holding("SKHY.KS", "Foreign Non-US", 18.0, "2026-12-01"),
            *[
                Holding(f"TPO{chr(ord('A') + i)}", f"Top {i}", 15.0 - i, "2026-12-01")
                for i in range(8)
            ],
            Holding("EXAA", "Rank 11 Excluded", 1.5, "2026-12-01"),
            Holding("EXBB", "Rank 12 Excluded", 1.0, "2026-12-01"),
        ]
        store.replace_holdings(conn, "XLK", xlk_holdings, stamp)
        conn.commit()

        ordered, tail = refresh.daily_flow_plan(conn, max_symbols=250, ssga_top_n=10)
        # Core symbols come first and are NOT in tail.
        for core_etf in CORE_INDEX_FLOW_ETFS:
            assert core_etf in ordered and core_etf not in tail
        assert "BRK-B" in ordered and "BRK-B" not in tail
        assert "BRK.B" not in ordered
        assert ordered.count("BRK-B") == 1
        # Non-US, indices, basket keys, and rank > 10 SSGA holdings are excluded.
        assert "YCA.L" not in ordered
        assert "SKHY.KS" not in ordered
        assert "SPX" not in ordered
        for basket_key in BASKET_MEMBERS:
            assert basket_key not in ordered
        assert "EXAA" not in ordered and "EXBB" not in ordered
        # Custom sector basket members are promoted into Core tier (never truncated into tail);
        # industry proxies and SSGA top-10 US holdings remain in non-blocking tail.
        assert "IONQ" in ordered and "IONQ" not in tail
        assert "RKLB" in ordered and "RKLB" not in tail
        assert "TPOA" in tail and "TPOH" in tail

        # Hard cap truncates ONLY from tail, never truncating Core tier.
        core_count = len([s for s in ordered if s not in tail])
        capped, capped_tail = refresh.daily_flow_plan(conn, max_symbols=core_count + 5)
        assert len(capped) == core_count + 5
        assert len(capped_tail) == 5
        too_small_cap, empty_tail = refresh.daily_flow_plan(conn, max_symbols=5)
        assert len(too_small_cap) == core_count
        assert empty_tail == frozenset()

        # Tail non-auth failure -> non_blocking=True (does NOT trigger has_blocking_failure).
        def fake_fetch_tail_err(sym: str) -> longbridge.Flow:
            if sym == "IONQ":
                raise RuntimeError("symbol unsupported")
            return longbridge.Flow("2026-12-01", 10.0, 5.0, 2.0, 1.0, 1.0, 1.0)

        res_tail = refresh.capture_flows(
            conn,
            ["SPY", "IONQ"],
            NOW,
            fetch=fake_fetch_tail_err,
            workers=1,
            non_blocking_symbols=frozenset({"IONQ"}),
        )
        by_sym = {r.symbol: r for r in res_tail}
        assert by_sym["SPY"].status == "updated"
        assert by_sym["IONQ"].status == "failed" and by_sym["IONQ"].non_blocking is True
        assert refresh.has_blocking_failure(res_tail) is False

        # Core failure -> blocking!
        def fake_fetch_core_err(sym: str) -> longbridge.Flow:
            if sym == "SPY":
                raise RuntimeError("upstream down")
            return longbridge.Flow("2026-12-01", 10.0, 5.0, 2.0, 1.0, 1.0, 1.0)

        res_core = refresh.capture_flows(
            conn,
            ["SPY", "IONQ"],
            NOW,
            fetch=fake_fetch_core_err,
            workers=1,
            skip_fresh=False,
            non_blocking_symbols=frozenset({"IONQ"}),
        )
        assert refresh.has_blocking_failure(res_core) is True

        # AuthError on a tail symbol -> STILL blocking (OAuth expired must surface loudly!).
        def fake_fetch_auth_err(sym: str) -> longbridge.Flow:
            if sym == "IONQ":
                raise longbridge.AuthError("Authentication failed: token expired")
            return longbridge.Flow("2026-12-01", 10.0, 5.0, 2.0, 1.0, 1.0, 1.0)

        res_auth = refresh.capture_flows(
            conn,
            ["SPY", "IONQ"],
            NOW,
            fetch=fake_fetch_auth_err,
            workers=1,
            skip_fresh=False,
            non_blocking_symbols=frozenset({"IONQ"}),
        )
        assert {r.symbol: r for r in res_auth}["IONQ"].non_blocking is False
        assert refresh.has_blocking_failure(res_auth) is True
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 8. Round-1 cross-family audit regressions
# ---------------------------------------------------------------------------


def test_r1_audit_cover_freshness_as_of_conflict_isolation_and_step_jump():
    # (H-A1 / S-M1) When Q2 cover-page is dropped (e.g. multi-class) while Q2 diluted exists,
    # daily_pit_mcap_series MUST use fresher Q2 diluted rather than stale Q1 cover-page.
    days = ["2026-05-04", "2026-08-10"]
    bars = _bars(days, [10.0, 20.0])
    facts = [
        _fact(
            "STOCK_SYN",
            ef.COVER_PAGE_SHARES_CONCEPT,
            value=100_000_000.0,
            end_date="2026-04-25",
            filed="2026-05-01",
            taxonomy="dei",
            accn="accn-q1",
        ),
        _fact(
            "STOCK_SYN",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=98_000_000.0,
            start_date="2026-01-01",
            end_date="2026-03-31",
            filed="2026-05-01",
            accn="accn-q1",
        ),
        # Q2 diluted filed 2026-08-05 (no Q2 cover row in DB after parser drop):
        _fact(
            "STOCK_SYN",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=140_000_000.0,
            start_date="2026-04-01",
            end_date="2026-06-30",
            filed="2026-08-05",
            accn="accn-q2",
        ),
    ]
    mcaps = domain_baskets.daily_pit_mcap_series(bars, facts)
    assert mcaps["2026-05-04"] == pytest.approx(10.0 * 100_000_000.0)
    assert mcaps["2026-08-10"] == pytest.approx(20.0 * 140_000_000.0)

    # (H-A2) Post-as_of restatement conflict MUST NOT wipe out historical as_of slice!
    hist_days = ["2026-02-20", "2026-03-01", "2026-09-01"]
    hist_bars = _bars(hist_days, [50.0, 52.0, 55.0])
    clean_facts = [
        _fact(
            "STOCK_SYN",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=100_000_000.0,
            start_date="2025-10-01",
            end_date="2025-12-31",
            filed="2026-02-15",
            accn="accn-fy25",
        ),
    ]
    # Add an un-snappable 1000x unit-typo restatement conflict filed AFTER as_of="2026-03-01".
    with_future_conflict = [
        *clean_facts,
        _fact(
            "STOCK_SYN",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=100_000_000_000.0,
            start_date="2025-10-01",
            end_date="2025-12-31",
            filed="2026-08-15",
            accn="accn-bad-q2",
        ),
    ]
    cut_clean = domain_baskets.daily_pit_mcap_series(hist_bars, clean_facts, as_of="2026-03-01")
    cut_future = domain_baskets.daily_pit_mcap_series(
        hist_bars, with_future_conflict, as_of="2026-03-01"
    )
    assert cut_future == cut_clean
    assert cut_future["2026-03-01"] == pytest.approx(52.0 * 100_000_000.0)
    # Whereas live (after 2026-08-15) sees the unresolved conflict and fails closed.
    assert domain_baskets.daily_pit_mcap_series(hist_bars, with_future_conflict) == {}

    # (S-A2 / N-R2-a) Unexplained consecutive-quarter classic 2:1 step jump blocks pre-jump
    # diluted quarters AND pre-jump cover-page rows filed on/before the pre-jump quarter filing.
    jump_days = ["2026-05-05", "2026-08-10"]
    jump_bars = _bars(jump_days, [40.0, 42.0])
    jump_facts = [
        _fact(
            "STOCK_JUMP",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=100_000_000.0,
            start_date="2026-01-01",
            end_date="2026-03-31",
            filed="2026-05-01",
            accn="j-q1",
        ),
        _fact(
            "STOCK_JUMP",
            ef.COVER_PAGE_SHARES_CONCEPT,
            value=100_000_000.0,
            end_date="2026-04-25",
            filed="2026-05-01",
            taxonomy="dei",
            accn="j-q1",
        ),
        _fact(
            "STOCK_JUMP",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            value=200_000_000.0,
            start_date="2026-04-01",
            end_date="2026-06-30",
            filed="2026-08-01",
            accn="j-q2",
        ),
    ]
    jump_mcaps = domain_baskets.daily_pit_mcap_series(jump_bars, jump_facts)
    assert "2026-05-05" not in jump_mcaps
    assert jump_mcaps["2026-08-10"] == pytest.approx(42.0 * 200_000_000.0)


def test_r1_audit_long_ew_short_cw_stays_ew_drawer_ignores_stale_cw_and_spx_purity(
    tmp_path, monkeypatch
):
    # (S-A1) 300-bar EW basket where CW facts only cover final 60 bars (< MIN_CAPPED_CW_BARS=252)
    # MUST stay on 300-bar equal_weight_fallback instead of truncating to 60 bars.
    long_days = _trading_days(300, start="2025-09-01")
    bars_long = {
        "SYN_A": _bars(long_days, [100.0 + 0.1 * i for i in range(300)]),
        "SYN_B": _bars(long_days, [50.0 + 0.05 * i for i in range(300)]),
        "SYN_C": _bars(long_days, [25.0 + 0.02 * i for i in range(300)]),
    }
    late_facts = {
        sym: [
            _fact(
                sym,
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=100_000_000.0,
                end_date=long_days[-61],
                filed=long_days[-60],
                taxonomy="dei",
                accn=f"late-{sym}",
            )
        ]
        for sym in bars_long
    }
    res_short_tail = data_baskets.build_basket_series(
        "SYN_LONG", ("SYN_A", "SYN_B", "SYN_C"), bars_long, late_facts
    )
    assert res_short_tail.weighting_mode == "equal_weight_fallback"
    assert len(res_short_tail.bars) == 300

    # (S-A2) Full-span Capped-CW exposes `unverified_after_filing_members`.
    full_facts = {
        sym: [
            _fact(
                sym,
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=(idx + 1) * 100_000_000.0,
                end_date=long_days[0],
                filed=long_days[0],
                taxonomy="dei",
                accn=f"f0-{sym}",
            ),
            _fact(
                sym,
                ef.COVER_PAGE_SHARES_CONCEPT,
                value=(idx + 1) * 100_000_000.0,
                end_date=long_days[150],
                filed=long_days[150],
                taxonomy="dei",
                accn=f"f1-{sym}",
            ),
            _fact(
                sym,
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                value=(idx + 1) * 100_000_000.0,
                start_date=(date.fromisoformat(long_days[150]) - timedelta(days=90)).isoformat(),
                end_date=long_days[150],
                filed=long_days[150],
                accn=f"f1-{sym}",
            ),
        ]
        for idx, sym in enumerate(bars_long)
    }
    res_full = data_baskets.build_basket_series(
        "SYN_LONG", ("SYN_A", "SYN_B", "SYN_C"), bars_long, full_facts
    )
    assert res_full.weighting_mode == "capped_cw"
    assert len(res_full.bars) == 300
    assert set(res_full.unverified_after_filing_members) == {"SYN_A", "SYN_B", "SYN_C"}

    # (S-M3) Drawer ignores stale stored Capped-CW holdings when live basket is EW fallback!
    db_path = tmp_path / "stale-drawer.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    short_days = _trading_days(10, start="2026-11-01")
    conn = connect(db_path)
    try:
        store.upsert_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(conn, "SPY", _bars(short_days, [100.0] * 10), "syn", "t")
        for idx, sym in enumerate(BASKET_MEMBERS["FINTECH"]):
            store.upsert_instrument(conn, sym, "stock", f"Fintech {idx}")
            store.upsert_bars(conn, sym, _bars(short_days, [100.0 + idx] * 10), "syn", "t")
        # Deliberately seed skewed stale Capped-CW holdings into etf_holdings with zero EDGAR facts.
        stale_holdings = [
            Holding(sym, f"Fintech {idx}", 28.0 if idx == 0 else 6.5454, short_days[-1])
            for idx, sym in enumerate(BASKET_MEMBERS["FINTECH"])
        ]
        store.replace_holdings(conn, "FINTECH", stale_holdings, "t")
        conn.commit()
    finally:
        conn.close()

    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            resp = client.get("/api/screens/sector", params={"symbol": "FINTECH"})
            assert resp.status_code == 200
            index_weights = [
                h["weight"] for h in resp.json()["holdings"] if h.get("role") != "ecosystem_giant"
            ]
            giant_weights = [
                h["weight"] for h in resp.json()["holdings"] if h.get("role") == "ecosystem_giant"
            ]
            assert all(
                w == pytest.approx(100.0 / len(BASKET_MEMBERS["FINTECH"])) for w in index_weights
            )
            assert all(w == 0.0 for w in giant_weights)
    finally:
        app.dependency_overrides.clear()

    # (S-A3) Non-SPX legacy & new basket members remain in spx_sectors.json for momentum
    # while being strictly excluded from events._spx_sector_members_map().
    spx_sectors = json.loads((DATA_DIR / "spx_sectors.json").read_text(encoding="utf-8"))
    events_xl_members = {
        sym for members in events_screen._spx_sector_members_map().values() for sym in members
    }
    for non_spx in ("OKLO", "SKHY", "CRWV", "NBIS", "IONQ", "RKLB", "ZS"):
        assert non_spx in spx_sectors
        assert non_spx not in events_xl_members

    # (S-N3) Cash placeholder tokens like USD/CASH are never eligible for Longbridge flows.
    assert refresh._eligible_flow_symbol("USD") is None
    assert refresh._eligible_flow_symbol("CASH") is None
    assert refresh._eligible_flow_symbol("BRK.B") == "BRK-B"
