"""100% synthetic offline tests for Fed rate path, ZQ futures, and CFTC TFF positioning."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest

from app.data import cftc, fed_futures, fred
from app.domain import fed_rate_path, positioning


def _yahoo_chart_payload(ticker: str, day_ts: int, close: float) -> dict:
    return {
        "chart": {
            "result": [
                {
                    "meta": {"symbol": ticker, "exchangeTimezoneName": "America/New_York"},
                    "timestamp": [day_ts],
                    "indicators": {
                        "quote": [
                            {
                                "open": [close],
                                "high": [close],
                                "low": [close],
                                "close": [close],
                                "volume": [1000],
                            }
                        ]
                    },
                }
            ],
            "error": None,
        }
    }


def test_zq_contract_specs_wrap_dec_to_jan_and_keep_fred_registry_untouched():
    specs = fed_futures.build_zq_contract_specs(date(2026, 11, 15), months=4)
    assert specs == [
        ("FF_FUT_202611", "ZQX26.CBT", "2026-11"),
        ("FF_FUT_202612", "ZQZ26.CBT", "2026-12"),
        ("FF_FUT_202701", "ZQF27.CBT", "2027-01"),
        ("FF_FUT_202702", "ZQG27.CBT", "2027-02"),
    ]
    assert fed_futures.build_zq_contract_specs(date(2026, 12, 1), months=0) == []
    assert len(fred.SPECS) == 17
    assert "EFFR" not in fred.SPECS
    assert fed_futures.FED_POLICY_FRED_SERIES["FED_EFFR"] == "EFFR"


def test_fetch_zq_strip_validates_bounds_and_skips_missing_or_errored_contracts():
    ts = int(datetime(2026, 12, 18, 17, 0, tzinfo=UTC).timestamp())
    seen_params: list[tuple[str, dict[str, str]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.append((req.url.path, dict(req.url.params)))
        ticker = req.url.path.rsplit("/", 1)[-1]
        if ticker == "ZQZ26.CBT":
            return httpx.Response(200, json=_yahoo_chart_payload(ticker, ts, 95.625))
        if ticker == "ZQF27.CBT":
            return httpx.Response(200, json=_yahoo_chart_payload(ticker, ts, 105.5))
        if ticker == "ZQG27.CBT":
            return httpx.Response(200, json=_yahoo_chart_payload(ticker, ts, 74.99))
        if ticker == "ZQH27.CBT":
            return httpx.Response(404, text="not found")
        if ticker == "ZQJ27.CBT":
            return httpx.Response(200, json={"chart": {"result": [], "error": None}})
        return httpx.Response(200, json=_yahoo_chart_payload(ticker, ts, 96.25))

    with httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(handler),
    ) as http:
        quotes = fed_futures.fetch_zq_strip(http, date(2026, 12, 18), months=6)

    assert len(seen_params) == 6
    assert all(params == {"range": "1mo", "interval": "1d"} for _, params in seen_params)
    assert quotes == [
        fed_futures.ZqContractQuote(
            contract_month="2026-12",
            series_key="FF_FUT_202612",
            ticker="ZQZ26.CBT",
            obs_date="2026-12-18",
            price=95.625,
            implied_rate=4.375,
        ),
        fed_futures.ZqContractQuote(
            contract_month="2027-05",
            series_key="FF_FUT_202705",
            ticker="ZQK27.CBT",
            obs_date="2026-12-18",
            price=96.25,
            implied_rate=3.75,
        ),
    ]


def test_fetch_fed_policy_fred_delegates_all_five_series():
    seen_ids: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        sid = req.url.params["id"]
        seen_ids.append(sid)
        assert req.url.params["cosd"] == "2024-01-01"
        return httpx.Response(200, text=f"observation_date,{sid}\n2026-12-18,4.25\n")

    with httpx.Client(base_url="https://fred.test", transport=httpx.MockTransport(handler)) as http:
        data = fed_futures.fetch_fed_policy_fred(http, "2024-01-01")

    assert seen_ids == ["DFEDTARU", "DFEDTARL", "EFFR", "DGS6MO", "DGS1"]
    assert set(data) == set(fed_futures.FED_POLICY_FRED_SERIES)
    assert data["FED_EFFR"] == [("2026-12-18", 4.25)]


def test_fed_rate_path_cuts_hikes_hold_missing_and_no_lookahead():
    # Cuts scenario: baseline EFFR=4.33%, +6m=3.83%, +11m (nearest to +12m)=3.58% -> +75bp cuts.
    futures_cuts = {
        "FF_FUT_202611": [("2026-11-25", 4.50)],  # expired before as_of month -> dropped
        "FF_FUT_202612": [("2026-12-18", 4.33), ("2026-12-25", 1.00)],  # future obs ignored
        "FF_FUT_202706": [("2026-12-18", 3.83)],
        "FF_FUT_202711": [("2026-12-18", 3.58)],
        "BAD_KEY": [("2026-12-18", 9.99)],
    }
    cuts = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=4.25,
        target_upper=4.50,
        effr=4.33,
        sofr=4.31,
        iorb=4.40,
        ust_3m=("2026-12-18", 4.20),
        ust_6m=("2026-12-18", 4.00),
        ust_1y=("2026-12-18", 3.80),
        ust_2y=("2026-12-18", 3.63),
        futures_series=futures_cuts,
    )
    assert cuts.target_mid == 4.375
    assert cuts.baseline_rate == 4.33
    assert cuts.baseline_source == "EFFR"
    assert [n.contract_month for n in cuts.futures_strip] == ["2026-12", "2027-06", "2027-11"]
    assert cuts.futures_strip[0].implied_rate == 4.33
    assert cuts.futures_strip[0].delta_vs_current_bp == 0.0
    assert cuts.futures_strip[1].delta_vs_current_bp == -50.0
    assert cuts.futures_strip[1].implied_cuts_25bp == 2.0
    assert cuts.terminal_6m_rate == 3.83
    assert cuts.terminal_12m_rate == 3.58
    assert cuts.priced_cuts_12m_bp == 75.0
    assert cuts.priced_cuts_12m_steps == 3.0
    assert cuts.front_curve_inversion_bp == -70.0
    assert "偏宽松" in cuts.stance_label_zh
    assert "降息 75bp / 3.00 次" in cuts.stance_label_zh

    # Hikes scenario falling back to target_mid when EFFR missing.
    hikes = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=4.00,
        target_upper=4.25,
        effr=None,
        sofr=None,
        iorb=None,
        ust_3m=None,
        ust_6m=None,
        ust_1y=None,
        ust_2y=("2026-12-20", 5.00),  # future UST date blocked by as_of PIT guard
        futures_series={"FF_FUT_202712": [("2026-12-18", 4.625)]},
    )
    assert hikes.baseline_rate == 4.125
    assert hikes.baseline_source == "TARGET_MID"
    assert hikes.priced_cuts_12m_bp == -50.0
    assert hikes.priced_cuts_12m_steps == -2.0
    assert hikes.front_curve_inversion_bp is None
    assert "偏紧缩" in hikes.stance_label_zh
    assert "加息 50bp / 2.00 次" in hikes.stance_label_zh

    # Hold scenario.
    hold = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=4.25,
        target_upper=4.25,
        effr=4.25,
        sofr=4.25,
        iorb=4.25,
        ust_3m=None,
        ust_6m=None,
        ust_1y=None,
        ust_2y=None,
        futures_series={"FF_FUT_202712": [("2026-12-18", 4.20)]},
    )
    assert hold.priced_cuts_12m_bp == 5.0
    assert "基本持平" in hold.stance_label_zh

    # Missing scenario (no futures within ±1m of +12m).
    missing = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-18",
        target_lower=None,
        target_upper=None,
        effr=None,
        sofr=None,
        iorb=None,
        ust_3m=None,
        ust_6m=None,
        ust_1y=None,
        ust_2y=None,
        futures_series={"FF_FUT_202703": [("2026-12-18", 4.10)]},
    )
    assert missing.baseline_rate is None
    assert missing.baseline_source is None
    assert missing.terminal_6m_rate is None
    assert missing.terminal_12m_rate is None
    assert missing.priced_cuts_12m_bp is None
    assert missing.stance_label_zh == "远期利率定价数据不足"


def test_cftc_tff_parse_dedup_series_keys_and_fetch():
    assert cftc.tff_series_key("es", "am_long") == "CFTC_TFF_ES_AM_LONG"
    assert cftc.tff_series_key("ZN", "LEV_PCT_OI_SHORT") == "CFTC_TFF_ZN_LEV_PCT_OI_SHORT"
    with pytest.raises(ValueError, match="unknown CFTC TFF symbol"):
        cftc.tff_series_key("DX", "am_long")
    with pytest.raises(ValueError, match="unknown CFTC TFF field"):
        cftc.tff_series_key("ES", "bad_field")

    raw = [
        {
            "report_date_as_yyyy_mm_dd": "2026-11-10T00:00:00.000",
            "asset_mgr_positions_long": "100000",
            "asset_mgr_positions_short": "20000",
            "pct_of_oi_asset_mgr_long": "30.5",
            "pct_of_oi_asset_mgr_short": "6.1",
            "lev_money_positions_long": "15000",
            "lev_money_positions_short": "40000",
            "pct_of_oi_lev_money_long": "4.5",
            "pct_of_oi_lev_money_short": "12.0",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
            "asset_mgr_positions_long": "95000",
            "asset_mgr_positions_short": "25000",
            "pct_of_oi_asset_mgr_long": None,
            "pct_of_oi_asset_mgr_short": "",
            "lev_money_positions_long": "12000",
            "lev_money_positions_short": "38000",
            "pct_of_oi_lev_money_long": "4.0",
            "pct_of_oi_lev_money_short": "11.5",
        },
        # Duplicate date: later row wins.
        {
            "report_date_as_yyyy_mm_dd": "2026-11-10T00:00:00.000",
            "asset_mgr_positions_long": "105000",
            "asset_mgr_positions_short": "19000",
            "pct_of_oi_asset_mgr_long": "31.2",
            "pct_of_oi_asset_mgr_short": "5.7",
            "lev_money_positions_long": "16000",
            "lev_money_positions_short": "41000",
            "pct_of_oi_lev_money_long": "4.8",
            "pct_of_oi_lev_money_short": "12.2",
        },
        # Bad rows dropped: negative count, negative pct_oi, NaN, malformed date.
        {
            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
            "asset_mgr_positions_long": "-1",
            "asset_mgr_positions_short": "100",
            "lev_money_positions_long": "10",
            "lev_money_positions_short": "20",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
            "asset_mgr_positions_long": "100",
            "asset_mgr_positions_short": "100",
            "pct_of_oi_asset_mgr_long": "-0.5",
            "lev_money_positions_long": "10",
            "lev_money_positions_short": "20",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
            "asset_mgr_positions_long": "NaN",
            "asset_mgr_positions_short": "100",
            "lev_money_positions_long": "10",
            "lev_money_positions_short": "20",
        },
        {
            "report_date_as_yyyy_mm_dd": "bad",
            "asset_mgr_positions_long": "100",
            "asset_mgr_positions_short": "100",
            "lev_money_positions_long": "10",
            "lev_money_positions_short": "20",
        },
        "not-a-dict",
    ]
    parsed = cftc.parse_tff_rows(raw)
    assert parsed == [
        cftc.TffReport("2026-11-03", 95000.0, 25000.0, None, None, 12000.0, 38000.0, 4.0, 11.5),
        cftc.TffReport("2026-11-10", 105000.0, 19000.0, 31.2, 5.7, 16000.0, 41000.0, 4.8, 12.2),
    ]
    with pytest.raises(ValueError, match="unexpected response"):
        cftc.parse_tff_rows({"error": "bad"})

    seen: list[tuple[str, dict[str, str]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url.copy_with(query=None)), dict(req.url.params)))
        return httpx.Response(200, json=[raw[2]])

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        fetched = cftc.fetch_tff(http, "ES", "2026-10-01", "2026-11-20")
        assert len(fetched) == 1
        assert seen[0][0] == cftc.TFF_BASE_URL
        assert "cftc_contract_market_code='13874A'" in seen[0][1]["$where"]
        assert "asset_mgr_positions_long" in seen[0][1]["$select"]
        assert "pct_of_oi_lev_money_short" in seen[0][1]["$select"]
        with pytest.raises(ValueError, match="unknown CFTC TFF symbol"):
            cftc.fetch_tff(http, "GC", "2026-10-01", "2026-11-20")


def test_tff_contract_summary_percentiles_crowding_and_pit_cutoff():
    assert "naaim.org" in positioning.NAAIM_UNAVAILABLE_NOTE
    days = ["2026-10-06", "2026-10-13", "2026-10-20", "2026-10-27", "2026-11-03"]
    am_long = [(d, 100.0 + i * 25.0) for i, d in enumerate(days)]
    am_short = [(d, 50.0) for d in days]
    lev_long = [(d, 40.0) for d in days]
    lev_short = [(d, 60.0 + i * 20.0) for i, d in enumerate(days)]
    # Add a future point that must be excluded when as_of="2026-11-03".
    am_long_with_future = [*am_long, ("2026-11-10", 9999.0)]
    am_short_with_future = [*am_short, ("2026-11-10", 0.0)]

    summary = positioning.summarize_tff_contract(
        "ES",
        "标普 500 期货",
        am_long=am_long_with_future,
        am_short=am_short_with_future,
        am_pct_oi_long=[("2026-11-03", 32.5)],
        am_pct_oi_short=[("2026-11-03", 8.0)],
        lev_long=lev_long,
        lev_short=lev_short,
        lev_pct_oi_long=[("2026-10-27", 5.0)],  # stale date: must NOT forward-fill to 11-03
        lev_pct_oi_short=[("2026-11-03", 18.0)],
        as_of="2026-11-03",
    )
    assert summary.as_of == "2026-11-03"
    assert summary.asset_manager.long == 200.0
    assert summary.asset_manager.short == 50.0
    assert summary.asset_manager.net == 150.0
    assert summary.asset_manager.net_change_1w == 25.0
    assert summary.asset_manager.net_pct_oi == 24.5
    assert summary.asset_manager.long_ratio_pct == 80.0
    assert summary.asset_manager.net_pct_3y == 100.0
    assert summary.asset_manager.crowd == "多头拥挤"

    assert summary.leveraged_money.net == -100.0
    assert summary.leveraged_money.net_change_1w == -20.0
    assert summary.leveraged_money.long_pct_oi is None
    assert summary.leveraged_money.short_pct_oi == 18.0
    assert summary.leveraged_money.net_pct_oi is None
    assert summary.leveraged_money.net_pct_3y == 0.0
    assert summary.leveraged_money.crowd == "空头拥挤"
    assert "多空分歧" in summary.divergence_note_zh

    empty = positioning.summarize_tff_contract(
        "NQ",
        "纳斯达克 100 期货",
        am_long=[],
        am_short=[],
        lev_long=[],
        lev_short=[],
    )
    assert empty.as_of is None
    assert empty.asset_manager.net is None
    assert empty.leveraged_money.net is None
    assert "不完整" in empty.divergence_note_zh


def test_fetch_zq_strip_retries_query2_on_429_respects_limiter_and_trips_breaker():
    from app.data import yahoo

    ts = int(datetime(2026, 12, 18, 17, 0, tzinfo=UTC).timestamp())
    requested_urls: list[str] = []
    sleeps: list[float] = []
    limiter_calls: list[int] = []

    class _CountingLimiter(yahoo.YahooRateLimiter):
        def acquire(self) -> float:
            limiter_calls.append(1)
            return 0.0

    # 1) Alternating query2 retry succeeds on HTTP 429 and resets breaker counter.
    def retry_handler(req: httpx.Request) -> httpx.Response:
        requested_urls.append(str(req.url))
        if req.url.host == "yahoo.test":
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json=_yahoo_chart_payload("ZQZ26.CBT", ts, 95.8))

    limiter = _CountingLimiter()
    breaker = yahoo.YahooCircuitBreaker(max_consecutive=2)
    with httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(retry_handler),
    ) as http:
        quotes = fed_futures.fetch_zq_strip(
            http,
            date(2026, 12, 18),
            months=1,
            limiter=limiter,
            breaker=breaker,
            sleeper=sleeps.append,
            backoff_seconds=(1.0,),
        )
    assert len(quotes) == 1
    assert quotes[0].implied_rate == 4.2
    assert len(requested_urls) == 2
    assert requested_urls[0].startswith("https://yahoo.test/")
    assert requested_urls[1].startswith("https://query2.finance.yahoo.com/")
    assert len(limiter_calls) == 2
    assert len(sleeps) == 1
    assert not breaker.is_open

    # 2) Persistent HTTP 429 trips breaker after max_consecutive contracts and halts loop early.
    calls_429: list[str] = []

    def always_429(req: httpx.Request) -> httpx.Response:
        calls_429.append(str(req.url))
        return httpx.Response(429)

    breaker2 = yahoo.YahooCircuitBreaker(max_consecutive=2)
    with httpx.Client(
        base_url="https://yahoo.test",
        transport=httpx.MockTransport(always_429),
    ) as http:
        empty_quotes = fed_futures.fetch_zq_strip(
            http,
            date(2026, 12, 18),
            months=6,
            breaker=breaker2,
            sleeper=lambda _: None,
            backoff_seconds=(0.1,),
        )
    assert empty_quotes == []
    assert breaker2.is_open
    # 2 contracts * (attempt 0 + 1 retry) = 4 requests total instead of 6 * 2 = 12
    assert len(calls_429) == 4
