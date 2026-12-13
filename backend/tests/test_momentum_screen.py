"""Momentum v4 page API (`GET /api/screens/momentum`) and `tb momentum scan`, on temp databases."""

import json
import math
import plistlib
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import main
from app.data import store
from app.data.fmp import Holding
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.domain.momentum import build_universe
from app.main import app
from app.screens.momentum import (
    SPX_MEMBERS,
    SPX_SECTORS,
    build_params,
    earnings_coverage,
    read_momentum,
)
from app.universe import BASKET_MEMBERS, XL
from tests.test_cli_snapshots import ENVELOPE, _cli
from tests.test_market_screen import NOW, dates

N = 280
DAYS = dates(N)
LAST = DAYS[-1]
FETCHED_AT = f"{LAST}T22:00:00+00:00"  # 18:00 in New York on the last session
COVERAGE_END = (date.fromisoformat(LAST) + timedelta(days=21)).isoformat()

# Leaders / pullbacks / laggard over 280 sessions (>= 253 + 20-day streak window).
PULLBACKS = {"NVDA": 0.0055, "AAPL": 0.0046, "XOM": 0.0048, "MSFT": 0.0042, "CRWV": 0.0044}


def compounding(rate: float, n: int = N, base: float = 100.0, wiggle: float = 0.006) -> list[float]:
    closes = [base]
    for i in range(1, n):
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(closes[-1] * (1.0 + rate + sign * wiggle))
    return closes


def turn(rate: float, flat: int = 210) -> list[float]:
    """Flat, then compounding: a fresh move the weekly RRG reads as 领先 (up) or 落后 (down)."""
    return [100.0] * flat + compounding(rate, N - flat + 1, wiggle=0.0)[1:]


def pullback(rise: float) -> tuple[list[float], list[float]]:
    closes = compounding(rise, N - 3)
    closes += [closes[-1] * 0.99**k for k in (1, 2, 3)]
    return closes, [2e6] * (N - 3) + [1.2e6] * 3


def put(conn: sqlite3.Connection, symbol: str, closes: list[float], volumes) -> None:
    store.upsert_instrument(conn, symbol, "stock", None)
    vols = volumes if isinstance(volumes, list) else [volumes] * len(closes)
    bars = [
        Bar(d, c, c, c, c, v) for d, c, v in zip(DAYS[: len(closes)], closes, vols, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "fmp", "t")


def seed(path: Path, earnings: bool = True) -> None:
    """SPY flat; XLK rising (strong XL), XLE falling (weak XL), SMH rising (strong theme).
    NVDA in XLK+SMH, AAPL in XLK, XOM in XLE, MSFT untagged, CRWV in AIDC basket,
    META extended leader in XLK (not pullback_ready), KO weak laggard in XLE."""
    conn = connect(path)
    put(conn, "SPY", [100.0] * N, 5e7)
    put(conn, "XLK", turn(0.004), 1e7)
    put(conn, "XLE", turn(-0.003), 1e7)
    put(conn, "SMH", turn(0.005), 1e7)
    for symbol, rise in PULLBACKS.items():
        put(conn, symbol, *pullback(rise))
    # META: strongest extended leader (zero pullback -> pullback_ready=False, ranked #1 by v4 score)
    put(conn, "META", compounding(0.0065, N), 2e6)
    # KO: weak laggard with slight wiggle so it receives a low v4 score and fails pullback_ready
    put(conn, "KO", compounding(0.0001, N, base=60.0, wiggle=0.010), 2e6)
    holdings = {"XLK": ["NVDA", "AAPL", "META"], "XLE": ["XOM", "KO"], "SMH": ["NVDA"]}
    for etf, assets in holdings.items():
        rows = [Holding(a, None, 20.0 - i, LAST) for i, a in enumerate(assets)]
        store.replace_holdings(conn, etf, rows, "t")
    if earnings:
        store.replace_earnings(conn, [("KO", COVERAGE_END), ("NVDA", "2099-01-01")], FETCHED_AT)
    else:
        pass
    conn.commit()
    conn.close()


def dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def symbols(body: dict) -> list[str]:
    return [c["symbol"] for c in body["candidates"]]


@pytest.fixture
def db_path(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "momentum.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    connect(path).close()
    return path


@pytest.fixture
def client(db_path):
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# --- store helpers ---------------------------------------------------------------------------


def test_recent_bars_is_one_batched_point_in_time_read(db_path):
    seed(db_path)
    conn = connect(db_path)
    out = store.recent_bars(conn, ["SPY", "AAPL", "SPY", "NOPE"], limit=5, as_of=DAYS[100])
    conn.close()
    assert set(out) == {"SPY", "AAPL", "NOPE"}
    assert [b.date for b in out["SPY"]] == DAYS[96:101]
    assert [b.date for b in out["AAPL"]] == DAYS[96:101]
    assert out["NOPE"] == []


def test_recent_bars_short_history_and_no_cutoff(db_path):
    seed(db_path)
    conn = connect(db_path)
    assert [b.date for b in store.recent_bars(conn, ["SPY"], limit=3)["SPY"]] == DAYS[-3:]
    assert len(store.recent_bars(conn, ["SPY"], limit=10_000)["SPY"]) == N
    assert store.recent_bars(conn, ["SPY"], limit=3, as_of="2000-01-01") == {"SPY": []}
    assert store.recent_bars(conn, [], limit=3) == {}
    conn.close()


def test_earnings_with_fetched_at(db_path):
    conn = connect(db_path)
    assert store.earnings_with_fetched_at(conn) == ([], None)
    store.replace_earnings(conn, [("B", "2026-01-02"), ("A", "2026-01-01")], "2026-01-01T00:00:00")
    assert store.earnings_with_fetched_at(conn) == (
        [("A", "2026-01-01"), ("B", "2026-01-02")],
        "2026-01-01T00:00:00",
    )
    conn.close()


@pytest.mark.parametrize(
    ("rows", "fetched_at", "expected"),
    [
        ([], "2026-11-06T22:00:00+00:00", None),
        ([("A", "2026-11-10")], None, None),
        ([("A", "2026-11-10")], "garbage", None),
        # 02:00 UTC is still the previous day in New York.
        ([("A", "2026-11-10")], "2026-11-07T02:00:00+00:00", ("2026-11-06", "2026-11-27")),
        ([("A", "2026-11-10")], "2026-11-07T02:00:00", ("2026-11-06", "2026-11-27")),
        ([("A", "2026-11-10")], "2026-11-07T15:00:00+00:00", ("2026-11-07", "2026-11-28")),
    ],
)
def test_earnings_coverage_is_never_fabricated(rows, fetched_at, expected):
    assert earnings_coverage(rows, fetched_at) == expected


# --- HTTP ------------------------------------------------------------------------------------


def test_default_returns_v4_leaderboard_with_split_strong_xl_and_themes(client, db_path):
    seed(db_path)
    body = client.get("/api/screens/momentum").json()
    assert body["as_of"] == LAST and body["version"] == "v4"
    assert body["sector_scope"] == "all" and body["only_pullback"] is False
    assert body["sector"] is None
    assert body["streak_window_days"] == 20
    assert body["params"]["top_n"] == 20 and body["params"]["streak_top_n"] == 20
    # Top 10 featured picks select 2 pullback setups, prioritizing strong XL (XLK) first
    assert len(body["featured_picks"]) == 2
    assert all(p["pullback_ready"] and p["is_featured"] for p in body["featured_picks"])
    assert body["featured_picks"][0]["primary_sector"] == "XLK"
    # Standard 11 XL and 13 Themes are strictly split
    assert [s["symbol"] for s in body["strong_xl"]] == ["XLK"]
    assert [s["symbol"] for s in body["strong_themes"]] == ["SMH"]
    assert (body["strong_xl"][0]["label"], body["strong_xl"][0]["group"]) == ("科技", "xl")
    assert (body["strong_themes"][0]["label"], body["strong_themes"][0]["group"]) == (
        "半导体",
        "themes",
    )

    # All 7 evaluated stocks are ranked strictly by v4 score (META #1 extended, KO last laggard)
    syms = symbols(body)
    assert len(syms) == 7
    assert syms[0] == "META" and syms[-1] == "KO"
    scores = [c["score"] for c in body["candidates"]]
    assert scores == sorted(scores, reverse=True)

    by = {c["symbol"]: c for c in body["candidates"]}
    assert by["META"]["pullback_ready"] is False
    assert "pullback_out_of_range" in by["META"]["pullback_reasons"]
    assert by["META"]["momentum_rank_pct"] == 100.0
    assert by["KO"]["momentum_rank_pct"] == 0.0

    nvda = by["NVDA"]
    assert (nvda["primary_sector"], nvda["primary_sector_label"]) == ("XLK", "科技")
    assert (nvda["theme_tags"], nvda["theme_labels"]) == (["SMH"], ["半导体"])
    assert nvda["strong_xl"] == "XLK" and nvda["strong_themes"] == ["SMH"]
    assert nvda["in_strong_xl"] is True and nvda["in_strong_theme"] is True
    assert nvda["pullback_ready"] is True and nvda["pullback_reasons"] == []
    assert nvda["z_63d"] is not None and nvda["z_126d"] is not None and nvda["z_252d"] is not None
    assert nvda["r2_126d"] is not None and nvda["r2_126d"] > 0.9
    assert nvda["downside_vol"] is not None and nvda["ma200"] > 0.0
    assert nvda["earnings_status"] == "clear"
    assert nvda["next_earnings"] == "2099-01-01" and nvda["days_to_earnings"] > 14

    assert (by["MSFT"]["primary_sector"], by["MSFT"]["theme_tags"]) == ("XLK", [])
    assert (by["CRWV"]["primary_sector"], by["CRWV"]["theme_tags"]) == ("XLK", ["AIDC"])
    assert by["XOM"]["primary_sector_label"] == "能源"

    assert body["earnings_coverage"] == {"start": LAST, "end": COVERAGE_END}
    cov = body["coverage"]
    spx = json.loads(SPX_MEMBERS.read_text())
    universe = build_universe(spx, BASKET_MEMBERS)
    assert cov["universe_count"] == len(universe)
    assert cov["tagged_count"] == len(universe) and cov["untagged_count"] == 0
    assert cov["evaluated_count"] == 7
    assert cov["pullback_ready_count"] == 5
    assert cov["strong_xl_count"] == 4  # NVDA, AAPL, MSFT, CRWV (META is GICS XLC!)
    assert cov["strong_theme_count"] == 1  # NVDA
    # Verify static GICS map covers 100% of universe with valid standard XL codes
    gics = json.loads(SPX_SECTORS.read_text())
    assert set(universe).issubset(gics)
    assert set(gics.values()).issubset(XL)
    assert len(body["sector_options"]) == 25
    assert body["params"]["w_63"] == 0.30
    assert body["params"]["w_126"] == 0.40
    assert body["params"]["w_252"] == 0.30
    assert body["params"]["min_bars"] == 253
    assert not any("财报日历数据为空" in w for w in body["warnings"])


def test_sector_scope_only_pullback_sector_and_top_n_filters(client, db_path):
    seed(db_path)
    url = "/api/screens/momentum"
    base = client.get(url).json()

    only_xl = client.get(url, params={"sector_scope": "strong_xl"}).json()
    assert set(symbols(only_xl)) == {"NVDA", "AAPL", "MSFT", "CRWV"}

    only_theme = client.get(url, params={"sector_scope": "strong_themes"}).json()
    assert symbols(only_theme) == ["NVDA"]

    only_pb = client.get(url, params={"only_pullback": True}).json()
    assert set(symbols(only_pb)) == set(PULLBACKS)
    assert all(c["pullback_ready"] for c in only_pb["candidates"])

    xl_pb = client.get(url, params={"sector_scope": "strong_xl", "only_pullback": True}).json()
    assert set(symbols(xl_pb)) == {"NVDA", "AAPL", "MSFT", "CRWV"}

    # Specific sector filter preserves full coverage/warnings and respects top_n AFTER sector match
    xle = client.get(url, params={"sector": "XLE", "top_n": 1}).json()
    assert symbols(xle) == ["XOM"] and xle["sector"] == "XLE"
    assert (xle["coverage"], xle["warnings"]) == (base["coverage"], base["warnings"])

    top2 = client.get(url, params={"top_n": 2}).json()
    assert len(top2["candidates"]) == 2 and top2["candidates"][0]["symbol"] == "META"


def test_empty_database_is_a_valid_empty_screen(client):
    response = client.get("/api/screens/momentum")
    assert response.status_code == 200
    body = response.json()
    assert body["as_of"] is None and body["candidates"] == []
    assert body["strong_xl"] == [] and body["strong_themes"] == []
    assert body["earnings_coverage"] is None
    assert any("SPY" in w for w in body["warnings"])


def test_missing_earnings_calendar_marks_unknown_and_warns(client, db_path):
    seed(db_path, earnings=False)
    body = client.get("/api/screens/momentum").json()
    assert body["earnings_coverage"] is None
    assert {c["earnings_status"] for c in body["candidates"]} == {"unknown"}
    assert any("财报日历数据为空" in w for w in body["warnings"])


@pytest.mark.parametrize(
    "params",
    [
        {"min_pullback_pct": 20},
        {"max_pullback_rvol": 0},
        {"earnings_blackout_days": -1},
        {"strong_xl_top_k": 0},
        {"top_n": -1},
        {"w_63": -0.1},
        {"w_63": 0, "w_126": 0, "w_252": 0},
        {"min_price": "nan"},
        {"min_price": "abc"},
        {"min_adr20_pct": -0.1},
        {"min_adr20_pct": 50.1},
        {"min_adr20_pct": "nan"},
        {"min_adr20_pct": "inf"},
        {"min_market_cap": 10},
        {"min_market_cap": "nan"},
        {"max_ann_vol": 0.55},
        {"max_ann_vol": 501},
        {"max_single_day_gap_pct": 0},
        {"max_single_day_gap_pct": 200.1},
        {"max_atr_pct": 0},
        {"max_atr_pct": 51},
        {"min_ttm_revenue": -1},
        {"per_sector_cap": 0},
        {"delta_lookback_sessions": 0},
        {"delta_lookback_sessions": 61},
        {"sector": "FOO"},
        {"sector_scope": "bogus"},
    ],
)
def test_invalid_query_is_422(client, db_path, params):
    seed(db_path)
    response = client.get("/api/screens/momentum", params=params)
    assert response.status_code == 422


def test_screen_writes_nothing(client, db_path):
    seed(db_path)
    before = dump(db_path)
    assert client.get("/api/screens/momentum").status_code == 200
    assert dump(db_path) == before
    conn = connect(db_path)
    assert all(store.get_bars(conn, basket) == [] for basket in BASKET_MEMBERS)
    conn.close()


def test_as_of_is_point_in_time_including_sector_strength(db_path):
    seed(db_path)
    cut = DAYS[-2]
    conn = connect(db_path)
    params = build_params(sector_scope="all", only_pullback=False)
    before = read_momentum(conn, NOW, params, as_of=cut)
    # Later bars that would flip every sector and stock must not change the cut-off result.
    future = [(date.fromisoformat(LAST) + timedelta(days=i)).isoformat() for i in range(1, 30)]
    for symbol in ("SPY", "XLK", "XLE", "SMH", "META", "KO", *PULLBACKS):
        price = 1.0 if symbol != "SPY" else 1000.0
        bars = [Bar(d, price, price, price, price, 1e9) for d in future]
        store.upsert_bars(conn, symbol, bars, "fmp", "t")
    conn.commit()
    after = read_momentum(conn, NOW, params, as_of=cut)
    conn.close()
    assert before.as_of == cut
    assert after.model_dump() == before.model_dump()
    assert [s.symbol for s in after.strong_xl] == ["XLK"]
    assert [s.symbol for s in after.strong_themes] == ["SMH"]
    assert any("幸存者偏差" in w for w in after.warnings)


def test_bad_as_of_is_rejected(db_path):
    conn = connect(db_path)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        read_momentum(conn, NOW, as_of="2026-1-1")
    conn.close()


# --- CLI -------------------------------------------------------------------------------------


def run(capsys, *args: str) -> tuple[int, str, str]:
    code = main(list(args), now=NOW)
    out, err = capsys.readouterr()
    return code, out, err


def payload(capsys, *args: str) -> dict:
    code, out, err = run(capsys, *args)
    assert (code, err) == (0, "")
    return json.loads(out)


def _strip_cli_enums(obj):
    if isinstance(obj, dict):
        return {k: _strip_cli_enums(v) for k, v in obj.items() if not k.endswith("_enum")}
    elif isinstance(obj, list):
        return [_strip_cli_enums(item) for item in obj]
    else:
        return obj


def test_cli_json_envelope(capsys, db_path):
    seed(db_path)
    body = payload(capsys, "momentum", "scan", "--db", str(db_path))
    assert set(body) == ENVELOPE
    assert (
        body["schema_version"],
        body["envelope_version"],
        body["stability"],
        body["command"],
    ) == ("tb.momentum.scan/1", "1.0", "experimental", "momentum scan")
    assert body["as_of"] == LAST and body["generated_at"] == "2026-11-06T15:00:00+00:00"
    assert "as_of" not in body["data"] and "warnings" not in body["data"]
    assert body["data"]["version"] == "v4"
    assert symbols(body["data"])[0] == "META"
    assert isinstance(body["warnings"], list)


def test_cli_flags(capsys, db_path):
    seed(db_path)
    db = ["--db", str(db_path)]
    xl = payload(capsys, "momentum", "scan", *db, "--sector-scope", "strong_xl")
    assert set(symbols(xl["data"])) == {"NVDA", "AAPL", "MSFT", "CRWV"}
    pb = payload(capsys, "momentum", "scan", *db, "--sector-scope", "strong_xl", "--only-pullback")
    assert set(symbols(pb["data"])) == {"NVDA", "AAPL", "MSFT", "CRWV"}
    xle = payload(capsys, "momentum", "scan", *db, "--sector", "XLE")
    assert symbols(xle["data"]) == ["XOM"]
    top2 = payload(capsys, "momentum", "scan", *db, "--top", "2")
    assert len(top2["data"]["candidates"]) == 2
    early = payload(capsys, "momentum", "scan", *db, "--as-of", DAYS[-5], "--only-pullback")
    assert early["as_of"] == DAYS[-5] and symbols(early["data"]) == []
    loose = payload(capsys, "momentum", "scan", *db, "--min-pullback", "0", "--max-rvol", "2")
    assert loose["data"]["params"]["min_pullback_pct"] == 0.0
    assert loose["data"]["params"]["max_pullback_rvol"] == 2.0
    strict = payload(capsys, "momentum", "scan", *db, "--min-adv", "1e12")
    assert strict["data"]["candidates"] == []


def test_cli_markdown(capsys, db_path):
    seed(db_path)
    code, out, err = run(capsys, "momentum", "scan", "--db", str(db_path), "--format", "md")
    assert (code, err) == (0, "")
    assert out.startswith(f"# 动量榜 · {LAST}")
    assert "## 标准 11 强板块（Top 3）" in out and "| XLK | 科技 |" in out
    assert "## 前 10 精选买点（最多 2 只）" in out
    assert "## 科技/AI 强主题" not in out
    assert "| 标准行业 |" in out and "**科技(XLK)" in out
    assert "SMH" not in out.split("## 动量榜")[1]
    assert f"财报日历覆盖：{LAST} 至 {COVERAGE_END}" in out
    assert "## 告警" in out


def test_cli_markdown_empty(capsys, db_path):
    code, out, _ = run(capsys, "momentum", "scan", "--db", str(db_path), "--format", "md")
    assert code == 0
    assert "# 动量榜 · 无数据" in out and "无符合条件的标的" in out and "缺少基准 SPY" in out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--min-pullback", "20"], "参数无效"),
        (["--max-rvol", "0"], "参数无效"),
        (["--strong-xl-top-k", "0"], "参数无效"),
        (["--min-adr20", "-1"], "参数无效"),
        (["--min-adr20", "55"], "参数无效"),
        (["--min-market-cap", "10"], "参数无效"),
        (["--max-ann-vol", "0.5"], "参数无效"),
        (["--max-single-day-gap", "0"], "参数无效"),
        (["--max-atr", "55"], "参数无效"),
        (["--per-sector-cap", "0"], "参数无效"),
        (["--delta-lookback", "0"], "参数无效"),
        (["--sector", "FOO"], "未知板块代码"),
    ],
)
def test_cli_invalid_values_exit_1(capsys, db_path, args, message):
    code, out, err = run(capsys, "momentum", "scan", "--db", str(db_path), *args)
    assert code == 10 and out == ""
    err_obj = json.loads(err)
    assert err_obj["schema_version"] == "tb.error/1"
    assert message in err_obj["error"]["message"]


@pytest.mark.parametrize(
    "args",
    [
        ["momentum"],
        ["momentum", "rank"],
        ["momentum", "scan", "--format", "xml"],
        ["momentum", "scan", "--sector-scope", "invalid"],
        ["momentum", "scan", "--as-of", "2026-1-1"],
        ["momentum", "scan", "--min-price", "abc"],
    ],
)
def test_cli_bad_arguments_exit_2(capsys, db_path, args):
    code, out, err = run(capsys, *args)
    assert code == 2 and out == "" and "usage:" in err


def test_cli_missing_database_exits_1_without_creating_it(capsys, tmp_path):
    path = tmp_path / "nope" / "missing.sqlite"
    code, out, err = run(capsys, "momentum", "scan", "--db", str(path))
    assert code == 20 and out == ""
    assert "数据库不存在" in json.loads(err)["error"]["message"]
    assert not path.parent.exists()


def test_cli_is_read_only(capsys, db_path):
    seed(db_path)
    before = dump(db_path)
    payload(capsys, "momentum", "scan", "--db", str(db_path))
    run(capsys, "momentum", "scan", "--db", str(db_path), "--format", "md")
    assert dump(db_path) == before


def test_cli_runs_as_a_process(db_path):
    seed(db_path)
    tb = str(Path(sys.executable).with_name("tb"))
    done = _cli([tb, "momentum", "scan", "--db", str(db_path)], db_path)
    assert done.returncode == 0, done.stderr
    body = json.loads(done.stdout)
    assert (body["command"], body["as_of"]) == ("momentum scan", LAST)
    assert math.isfinite(body["data"]["candidates"][0]["score"])


def test_screen_alignment_fallback_syncs_sector_strength_and_warns_without_survivor_bias(
    client, db_path, monkeypatch
):
    """Fallback when latest SPY session has <80% alignment syncs BOTH sectors and stocks."""
    import app.screens.momentum as momentum_screen_mod

    pool = ["META", "NVDA", "AAPL", "XOM", "MSFT", "KO", "STK1", "STK2", "STK3", "STK4"]
    monkeypatch.setattr(momentum_screen_mod, "_spx_members", lambda: tuple(pool))
    monkeypatch.setattr(momentum_screen_mod, "BASKET_MEMBERS", {})
    monkeypatch.setattr(
        momentum_screen_mod,
        "_spx_sectors",
        lambda: dict.fromkeys(pool, "XLK"),
    )

    conn = connect(db_path)
    put(conn, "SPY", [100.0] * N, 5e7)
    # XLK rises through DAYS[-2] (strong XL on DAYS[-2]), then crashes on DAYS[-1]
    xlk_closes = turn(0.004)
    xlk_closes[-1] = 1.0
    put(conn, "XLK", xlk_closes, 1e7)
    put(conn, "XLE", turn(-0.003), 1e7)
    # Only META has bars through DAYS[-1] (1/10 = 10%); 8 more stocks end on DAYS[-2] (9/10 = 90%);
    # STK4 has no bars at all.
    put(conn, "META", compounding(0.0060, N), 2e6)
    for idx, sym in enumerate(pool[1:-1], start=1):
        put(conn, sym, compounding(0.001 + idx * 0.0004, N - 1), 2e6)
    conn.commit()
    conn.close()

    res = client.get("/api/screens/momentum")
    assert res.status_code == 200
    body = res.json()
    assert body["as_of"] == DAYS[-2]
    assert len(body["candidates"]) == 9
    # Sector strengths MUST be computed as of fallback DAYS[-2], before XLK's DAYS[-1] crash.
    assert [s["symbol"] for s in body["strong_xl"]] == ["XLK"]
    fb_warnings = [w for w in body["warnings"] if "已自动回退至最近完整对齐日" in w]
    assert len(fb_warnings) == 1
    assert body["warnings"][0] == fb_warnings[0]
    assert DAYS[-1] in fb_warnings[0] and DAYS[-2] in fb_warnings[0]
    assert not any("幸存者偏差" in w for w in body["warnings"])

    # Explicit as_of=DAYS[-1] via read_momentum must NOT fall back and reflects XLK's crash.
    conn = connect(db_path)
    try:
        explicit = read_momentum(conn, NOW, as_of=DAYS[-1])
    finally:
        conn.close()
    assert explicit.as_of == DAYS[-1]
    assert [c.symbol for c in explicit.candidates] == ["META"]
    assert explicit.strong_xl == []
    assert any("1/10" in w and "低于 80%" in w for w in explicit.warnings)


def test_launchd_refresh_plist_runs_daily_refresh_and_yahoo_spx():
    plist_path = (
        Path(__file__).resolve().parents[2] / "ops" / "launchd" / "com.tradingboard.refresh.plist"
    )
    with plist_path.open("rb") as fh:
        data = plistlib.load(fh)
    assert data["Label"] == "com.tradingboard.refresh"
    cmd = data["ProgramArguments"][-1]
    assert "make refresh" in cmd
    assert "make refresh-spx SOURCE=yahoo" in cmd
    assert data["EnvironmentVariables"]["LONGBRIDGE_REGION"] == "global"


def _put_ranged(
    conn: sqlite3.Connection,
    symbol: str,
    closes: list[float],
    volumes: float,
    range_pct: float,
    *,
    corrupt_last_low: bool = False,
) -> None:
    store.upsert_instrument(conn, symbol, "stock", None)
    ratio = 1.0 + range_pct / 100.0
    half_factor = math.sqrt(ratio)
    bars: list[Bar] = []
    for idx, (day, close) in enumerate(zip(DAYS[: len(closes)], closes, strict=True)):
        low = close / half_factor
        high = low * ratio
        if corrupt_last_low and idx == len(closes) - 1:
            low = 0.0
        else:
            pass
        bars.append(Bar(day, close, high, low, close, volumes))
    store.upsert_bars(conn, symbol, bars, "synthetic", "t")


def test_high_atr_swing_preset_api_cli_parity_and_markdown(client, db_path, capsys, monkeypatch):
    """End-to-end synthetic API + CLI + Markdown test for ADR20%/ATR14% and swing preset."""
    import app.screens.momentum as momentum_screen_mod

    pool = ("STOCK_LEAD", "STOCK_SWING", "STOCK_WEAK", "STOCK_ILLIQ", "STOCK_BAD_ADR")
    monkeypatch.setattr(momentum_screen_mod, "_spx_members", lambda: pool)
    monkeypatch.setattr(momentum_screen_mod, "BASKET_MEMBERS", {})
    monkeypatch.setattr(
        momentum_screen_mod,
        "_spx_sectors",
        lambda: {
            "STOCK_LEAD": "XLK",
            "STOCK_SWING": "XLE",
            "STOCK_WEAK": "XLE",
            "STOCK_ILLIQ": "XLK",
            "STOCK_BAD_ADR": "XLK",
        },
    )

    conn = connect(db_path)
    put(conn, "SPY", [100.0] * N, 5e7)
    put(conn, "XLK", turn(0.004), 1e7)
    put(conn, "XLE", turn(-0.003), 1e7)
    put(conn, "SMH", turn(0.005), 1e7)
    # STOCK_LEAD: strong XLK, ADV > $50M, low ADR 1.8%
    _put_ranged(conn, "STOCK_LEAD", compounding(0.0050, N, base=100.0), 1_500_000.0, 1.8)
    # STOCK_SWING: weak XL (XLE) but in strong theme SMH, ADV > $50M, high ADR 4.8%
    _put_ranged(conn, "STOCK_SWING", compounding(0.0042, N, base=100.0), 1_500_000.0, 4.8)
    # STOCK_WEAK: weak XL (XLE) and no strong theme, ADV > $50M, high ADR 5.2%
    _put_ranged(conn, "STOCK_WEAK", compounding(0.0036, N, base=100.0), 1_500_000.0, 5.2)
    # STOCK_ILLIQ: strong XLK, high ADR 5.5%, but ADV ~$25M (< $50M)
    _put_ranged(conn, "STOCK_ILLIQ", compounding(0.0034, N, base=50.0), 300_000.0, 5.5)
    # STOCK_BAD_ADR: strong XLK, ADV > $50M, corrupted last low -> adr20_pct=None, atr14_pct=None
    _put_ranged(
        conn,
        "STOCK_BAD_ADR",
        compounding(0.0022, N, base=100.0),
        1_500_000.0,
        4.5,
        corrupt_last_low=True,
    )
    store.replace_holdings(conn, "SMH", [Holding("STOCK_SWING", None, 15.0, LAST)], "t")
    conn.commit()
    conn.close()

    # 1. Default API exposes adr20_pct, atr14_pct, params.min_adr20_pct=0.0, and keeps all 5.
    default_body = client.get("/api/screens/momentum", params={"top_n": 0}).json()
    assert default_body["params"]["min_adr20_pct"] == 0.0
    assert len(default_body["candidates"]) == 5
    by_sym = {c["symbol"]: c for c in default_body["candidates"]}
    assert by_sym["STOCK_LEAD"]["adr20_pct"] == pytest.approx(1.8, abs=1e-9)
    assert by_sym["STOCK_SWING"]["adr20_pct"] == pytest.approx(4.8, abs=1e-9)
    assert by_sym["STOCK_SWING"]["atr14_pct"] > 3.0
    assert by_sym["STOCK_BAD_ADR"]["adr20_pct"] is None
    assert by_sym["STOCK_BAD_ADR"]["atr14_pct"] is None

    # 2. High-ATR swing preset via HTTP API isolates STOCK_SWING cleanly.
    preset_body = client.get(
        "/api/screens/momentum",
        params={
            "sector_scope": "strong_any",
            "min_avg_dollar_volume": 50_000_000,
            "min_adr20_pct": 3.5,
            "top_n": 0,
        },
    ).json()
    assert symbols(preset_body) == ["STOCK_SWING"]
    assert preset_body["params"]["min_adr20_pct"] == 3.5
    assert preset_body["params"]["min_avg_dollar_volume"] == 50_000_000.0

    # 3. Server/client post-filter parity on the same ADV=$50M universe.
    adv50_all = client.get(
        "/api/screens/momentum",
        params={
            "sector_scope": "all",
            "min_avg_dollar_volume": 50_000_000,
            "min_adr20_pct": 0.0,
            "top_n": 0,
        },
    ).json()
    client_filtered = [
        c
        for c in adv50_all["candidates"]
        if c["in_strong_sector"] and c["adr20_pct"] is not None and c["adr20_pct"] >= 3.5
    ]
    assert client_filtered == preset_body["candidates"]

    # 4. CLI JSON and Markdown parity (including ADR20%/ATR14% headers and em-dash for None).
    cli_preset = payload(
        capsys,
        "momentum",
        "scan",
        "--db",
        str(db_path),
        "--sector-scope",
        "strong_any",
        "--min-adv",
        "50000000",
        "--min-adr20",
        "3.5",
        "--top",
        "0",
    )
    assert symbols(cli_preset["data"]) == ["STOCK_SWING"]
    assert _strip_cli_enums(cli_preset["data"]["candidates"]) == preset_body["candidates"]
    assert cli_preset["data"]["sector_scope_enum"] == {
        "code": "strong_any",
        "label": "强行业或强主题",
    }
    assert cli_preset["data"]["candidates"][0]["trend_state_enum"]["code"] == "uptrend"

    code, md_out, err = run(
        capsys, "momentum", "scan", "--db", str(db_path), "--format", "md", "--top", "0"
    )
    assert (code, err) == (0, "")
    assert "| ADR20% | ATR14% |" in md_out
    assert "4.8%" in md_out
    assert "最小 ADR20%：0.0%" in md_out
    board_md = md_out.split("## 动量榜")[1]
    bad_row = next(line for line in board_md.splitlines() if "| STOCK_BAD_ADR |" in line)
    assert "| — | — |" in bad_row


def test_institutional_screener_v5_end_to_end_api_cli_pit_and_brief(
    client, db_path, capsys, monkeypatch
):
    """End-to-end SQLite + HTTP API + CLI JSON/MD test for v5 hygiene, PIT SEC facts,
    per_sector_cap, weekly_delta, valuation_brief, and strict read-only semantics."""
    import app.screens.momentum as momentum_screen_mod
    from app.domain.edgar_facts import FinancialFact

    pool = (
        "STOCK_GROWTH",
        "STOCK_A2",
        "STOCK_A3",
        "STOCK_A4",
        "STOCK_CYCLE",
        "STOCK_BIO_PRE",
    )
    monkeypatch.setattr(momentum_screen_mod, "_spx_members", lambda: pool)
    monkeypatch.setattr(momentum_screen_mod, "BASKET_MEMBERS", {})
    monkeypatch.setattr(
        momentum_screen_mod,
        "_spx_sectors",
        lambda: {
            "STOCK_GROWTH": "XLK",
            "STOCK_A2": "XLK",
            "STOCK_A3": "XLK",
            "STOCK_A4": "XLK",
            "STOCK_CYCLE": "XLI",
            "STOCK_BIO_PRE": "XLV",
        },
    )

    conn = connect(db_path)
    put(conn, "SPY", [100.0] * N, 5e7)
    put(conn, "XLK", turn(0.004), 1e7)
    put(conn, "XLI", turn(0.002), 1e7)
    put(conn, "XLV", turn(-0.002), 1e7)
    put(conn, "US10Y", [4.2] * N, None)

    rates = {
        "STOCK_GROWTH": 0.0052,
        "STOCK_A2": 0.0048,
        "STOCK_A3": 0.0045,
        "STOCK_A4": 0.0042,
        "STOCK_CYCLE": 0.0034,
        "STOCK_BIO_PRE": 0.0030,
    }
    latest_close: dict[str, float] = {}
    for sym, r in rates.items():
        cs = compounding(r, N, base=100.0, wiggle=0.004)
        latest_close[sym] = cs[-1]
        if sym == "STOCK_A2":
            # Inject +28% single-day overnight gap 15 sessions before LAST -> blocked by gap<=15.
            store.upsert_instrument(conn, sym, "stock", None)
            ratio = 1.02
            half_f = math.sqrt(ratio)
            bars = []
            for idx, (day, c) in enumerate(zip(DAYS[:N], cs, strict=True)):
                low = c / half_f
                high = low * ratio
                op = c
                if idx == N - 15:
                    op = cs[idx - 1] * 1.28
                    high = max(high, op)
                else:
                    pass
                bars.append(Bar(day, op, high, low, c, 1_500_000.0))
            store.upsert_bars(conn, sym, bars, "synthetic", "t")
        else:
            _put_ranged(conn, sym, cs, 1_500_000.0, 2.0)

    as_of_dt = date.fromisoformat(LAST)
    q_ends = [as_of_dt - timedelta(days=40 + 91 * k) for k in (3, 2, 1, 0)]
    q_starts = [q_ends[0] - timedelta(days=90), *[d + timedelta(days=1) for d in q_ends[:-1]]]

    all_facts: list[FinancialFact] = []
    for sym in pool:
        shares = 25_000_000_000.0 / latest_close[sym]
        for qi in range(4):
            # STOCK_BIO_PRE Q4 filed AFTER LAST (+3 days) -> MUST NOT LEAK!
            filed_dt = (
                as_of_dt + timedelta(days=3)
                if (sym == "STOCK_BIO_PRE" and qi == 3)
                else (as_of_dt - timedelta(days=10) if qi == 3 else q_ends[qi] + timedelta(days=20))
            )
            form = "10-K" if qi == 3 else "10-Q"
            accn = f"{sym}-000{qi + 1}"
            for concept, unit, val_num in (
                ("Revenues", "USD", 1_000_000_000.0),
                ("NetIncomeLoss", "USD", 200_000_000.0),
                ("NetCashProvidedByUsedInOperatingActivities", "USD", 250_000_000.0),
                ("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", shares),
            ):
                all_facts.append(
                    FinancialFact(
                        symbol=sym,
                        cik="0000000001",
                        taxonomy="us-gaap",
                        concept=concept,
                        start_date=q_starts[qi].isoformat(),
                        end_date=q_ends[qi].isoformat(),
                        value=val_num,
                        unit=unit,
                        form=form,
                        accn=accn,
                        filed=filed_dt.isoformat(),
                    )
                )
    store.upsert_financial_facts(conn, all_facts)
    conn.commit()
    conn.close()

    before = dump(db_path)

    # HTTP API with v5 institutional filters + per_sector_cap=2 + valuation brief.
    res = client.get(
        "/api/screens/momentum",
        params={
            "min_market_cap": 10_000_000_000,
            "max_single_day_gap_pct": 15,
            "min_ttm_revenue": 100_000_000,
            "require_positive_ocf": True,
            "per_sector_cap": 2,
            "with_valuation_brief": True,
            "top_n": 10,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["version"] == "v4"
    assert body["screener_version"] == "v5"
    assert body["coverage"]["survivorship_bias_disclosed"] is True
    # STOCK_A2 excluded by +28% gap; STOCK_BIO_PRE excluded by missing PIT 4Q (filed > LAST);
    # XLK capped at 2 -> STOCK_GROWTH & STOCK_A3 kept, STOCK_A4 capped, STOCK_CYCLE promoted!
    assert symbols(body) == ["STOCK_GROWTH", "STOCK_A3", "STOCK_CYCLE"]
    assert body["coverage"]["excluded_by_vol_or_gap"] == 1
    assert body["coverage"]["excluded_by_missing_data"] == 1
    assert body["coverage"]["excluded_by_sector_cap"] == 1
    assert body["weekly_delta"]["prior_as_of"] == DAYS[-6]
    assert body["candidates"][0]["valuation_brief"] is not None
    assert body["candidates"][0]["valuation_brief"]["revenue_ttm"] == pytest.approx(4e9, rel=1e-6)

    # Exact CLI JSON parity and Markdown rendering (zero DB writes!).
    cli_json = payload(
        capsys,
        "momentum",
        "scan",
        "--db",
        str(db_path),
        "--min-market-cap",
        "10000000000",
        "--max-single-day-gap",
        "15",
        "--min-ttm-revenue",
        "100000000",
        "--require-positive-ocf",
        "--per-sector-cap",
        "2",
        "--with-valuation-brief",
        "--top",
        "10",
    )
    assert _strip_cli_enums(cli_json["data"]["candidates"]) == body["candidates"]
    assert _strip_cli_enums(cli_json["data"]["weekly_delta"]) == body["weekly_delta"]
    assert cli_json["data"]["candidates"][0]["valuation_brief"]["business_model_enum"]["code"] in {
        "growth",
        "cycle",
        "saas_capex",
        "new",
    }
    assert cli_json["data"]["screener_version"] == "v5"

    code, md_out, err = run(
        capsys,
        "momentum",
        "scan",
        "--db",
        str(db_path),
        "--min-market-cap",
        "10000000000",
        "--max-single-day-gap",
        "15",
        "--per-sector-cap",
        "2",
        "--with-valuation-brief",
        "--format",
        "md",
    )
    assert (code, err) == (0, "")
    assert "筛选器 v5" in md_out
    assert "## 周度增量变化" in md_out
    assert "## 客观估值摘要（按需内联）" in md_out
    assert dump(db_path) == before

    # Upward gap limit > 100% up to 200% is accepted (matches documented (0, 200] range).
    res_gap_150 = client.get("/api/screens/momentum", params={"max_single_day_gap_pct": 150.0})
    assert res_gap_150.status_code == 200
    assert res_gap_150.json()["params"]["max_single_day_gap_pct"] == pytest.approx(150.0)


def test_valuation_brief_pe_5y_pct_matches_valuation_studio_on_5y_history(db_path, monkeypatch):
    """`with_valuation_brief=True` loads 5Y bars for chosen candidates so `pe_5y_pct` is populated
    and matches `screens/valuation.read_facts` bit-for-bit without affecting momentum ranking."""
    from app.domain.edgar_facts import FinancialFact
    from app.screens import momentum as mom_screen
    from app.screens import valuation as val_screen

    monkeypatch.setattr(mom_screen, "_spx_members", lambda: ["STOCK_GROWTH", "STOCK_CYCLE"])
    monkeypatch.setattr(
        mom_screen, "_spx_sectors", lambda: {"STOCK_GROWTH": "XLK", "STOCK_CYCLE": "XLI"}
    )
    monkeypatch.setattr(mom_screen, "BASKET_MEMBERS", {})
    mom_screen.memo.clear()

    # 1300 trading days (~5.1 years) + 20 consecutive quarters of SEC financial_facts.
    long_days = dates(1300)
    as_of = long_days[-1]
    as_of_dt = date.fromisoformat(as_of)
    conn = connect(db_path)

    def _put_long(sym: str, closes: list[float], kind: str = "stock") -> None:
        store.upsert_instrument(conn, sym, kind, f"Synthetic {sym}")
        bars = [
            Bar(d, c, c * 1.01, c * 0.99, c, 2_000_000.0)
            for d, c in zip(long_days, closes, strict=True)
        ]
        store.upsert_bars(conn, sym, bars, "fmp", f"{as_of}T22:00:00+00:00")

    _put_long("SPY", [100.0 + 0.02 * i for i in range(1300)], kind="etf")
    _put_long("XLK", [100.0 * (1.0005**i) for i in range(1300)], kind="etf")
    _put_long("XLI", [100.0 * (1.0003**i) for i in range(1300)], kind="etf")

    # Deterministic price oscillation across 5 years ending in a clean Stage-2 uptrend.
    growth_closes = [80.0 * (1.0007**i) * (1.0 + 0.15 * math.sin(i / 75.0)) for i in range(1300)]
    cycle_closes = [60.0 * (1.0004**i) for i in range(1300)]
    _put_long("STOCK_GROWTH", growth_closes)
    _put_long("STOCK_CYCLE", cycle_closes)

    # Seed 20 consecutive quarterly SEC facts (~5 years) ending 35 days before as_of.
    q_end = as_of_dt - timedelta(days=35)
    q_dates: list[tuple[str, str, str]] = []
    for _ in range(20):
        q_start = q_end - timedelta(days=89)
        q_dates.append(
            (q_start.isoformat(), q_end.isoformat(), (q_end + timedelta(days=20)).isoformat())
        )
        q_end = q_start - timedelta(days=1)
    q_dates.reverse()

    facts: list[FinancialFact] = []
    for idx, (s_d, e_d, f_d) in enumerate(q_dates, 1):
        form = "10-K" if idx % 4 == 0 else "10-Q"
        accn = f"0005-{idx:04d}"
        rev = 1.0e9 * (1.02**idx)
        ni = 2.0e8 * (1.015**idx)
        ocf = 2.4e8 * (1.015**idx)
        facts.extend(
            [
                FinancialFact(
                    "STOCK_GROWTH",
                    "0000000005",
                    "us-gaap",
                    "Revenues",
                    s_d,
                    e_d,
                    rev,
                    "USD",
                    form,
                    accn,
                    f_d,
                ),
                FinancialFact(
                    "STOCK_GROWTH",
                    "0000000005",
                    "us-gaap",
                    "NetIncomeLoss",
                    s_d,
                    e_d,
                    ni,
                    "USD",
                    form,
                    accn,
                    f_d,
                ),
                FinancialFact(
                    "STOCK_GROWTH",
                    "0000000005",
                    "us-gaap",
                    "NetCashProvidedByUsedInOperatingActivities",
                    s_d,
                    e_d,
                    ocf,
                    "USD",
                    form,
                    accn,
                    f_d,
                ),
                FinancialFact(
                    "STOCK_GROWTH",
                    "0000000005",
                    "us-gaap",
                    "WeightedAverageNumberOfDilutedSharesOutstanding",
                    s_d,
                    e_d,
                    100e6,
                    "shares",
                    form,
                    accn,
                    f_d,
                ),
                FinancialFact(
                    "STOCK_GROWTH",
                    "0000000005",
                    "us-gaap",
                    "StockholdersEquity",
                    e_d,
                    e_d,
                    5.0e9,
                    "USD",
                    form,
                    accn,
                    f_d,
                ),
            ]
        )
    store.upsert_financial_facts(conn, facts)
    store.replace_earnings(
        conn,
        [("SYN_COV", (as_of_dt + timedelta(days=25)).isoformat())],
        f"{as_of}T22:00:00+00:00",
    )
    conn.commit()

    base_screen = read_momentum(conn, NOW, build_params(with_valuation_brief=False), as_of=as_of)
    brief_screen = read_momentum(conn, NOW, build_params(with_valuation_brief=True), as_of=as_of)
    val_resp = val_screen.read_valuation_facts(conn, NOW, symbols=["STOCK_GROWTH"], as_of=as_of)
    conn.close()

    # Strict one-way isolation: scores and order unchanged.
    assert [c.symbol for c in brief_screen.candidates] == [c.symbol for c in base_screen.candidates]
    assert [c.score for c in brief_screen.candidates] == [c.score for c in base_screen.candidates]

    cand = next(c for c in brief_screen.candidates if c.symbol == "STOCK_GROWTH")
    val_row = next(r for r in val_resp.rows if r.symbol == "STOCK_GROWTH")
    assert cand.valuation_brief is not None
    assert val_row.pe_5y.percentile_5y is not None
    assert cand.valuation_brief.pe_5y_pct is not None
    assert cand.valuation_brief.pe_5y_pct == pytest.approx(val_row.pe_5y.percentile_5y, abs=1e-9)
