"""Pure zero-I/O deterministic US Tier-1 macro release calendar (2025–2027).

Contains the official scheduled US release calendar for:
- FOMC Rate Decisions (Federal Reserve, 14:00 America/New_York)
- US CPI Consumer Price Index (BLS, 08:30 America/New_York)
- US Core PCE Price Index / Personal Income & Outlays (BEA, 08:30 America/New_York)
- US Nonfarm Payrolls / Employment Situation (BLS, 08:30 America/New_York)

Strictly zero I/O, zero network/HTTP, zero database imports. Uses `zoneinfo.ZoneInfo`
for deterministic EST (UTC-5) / EDT (UTC-4) conversions.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")

MacroEventCode = Literal["FOMC", "CPI", "PCE", "NFP"]
MacroWindowTag = Literal["within_72h", "upcoming"]

_EVENT_META: dict[MacroEventCode, tuple[str, time, Literal["rates", "cross"], str]] = {
    "FOMC": ("美联储 FOMC 利率决议", time(14, 0), "rates", "决议"),
    "CPI": ("美国 CPI 消费者物价指数公布", time(8, 30), "rates", "公布"),
    "PCE": ("美国核心 PCE 物价指数公布", time(8, 30), "rates", "公布"),
    "NFP": ("美国非农就业报告 (NFP) 公布", time(8, 30), "cross", "公布"),
}

# Official Federal Reserve FOMC decision dates (day 2 of 2-day policy meetings, 14:00 ET).
_FOMC_DATES: tuple[str, ...] = (
    # 2025
    "2025-01-29",
    "2025-03-19",
    "2025-05-07",
    "2025-06-18",
    "2025-07-30",
    "2025-09-17",
    "2025-10-29",
    "2025-12-10",
    # 2026
    "2026-01-28",
    "2026-03-18",
    "2026-04-29",
    "2026-06-17",
    "2026-07-29",
    "2026-09-16",
    "2026-10-28",
    "2026-12-09",
    # 2027 (official Fed schedule; Oct 26-27 strategy-only session excluded)
    "2027-01-27",
    "2027-03-17",
    "2027-04-28",
    "2027-06-09",
    "2027-07-28",
    "2027-09-15",
    "2027-11-17",
    "2027-12-15",
)

# Official BLS Consumer Price Index (CPI) release dates (08:30 ET).
_CPI_DATES: tuple[str, ...] = (
    # 2025
    "2025-01-15",
    "2025-02-12",
    "2025-03-12",
    "2025-04-10",
    "2025-05-13",
    "2025-06-11",
    "2025-07-11",
    "2025-08-13",
    "2025-09-11",
    "2025-10-24",
    "2025-11-11",
    "2025-12-10",
    # 2026
    "2026-01-13",
    "2026-02-13",
    "2026-03-11",
    "2026-04-10",
    "2026-05-12",
    "2026-06-10",
    "2026-07-14",
    "2026-08-12",
    "2026-09-11",
    "2026-10-14",
    "2026-11-10",
    "2026-12-10",
    # 2027
    "2027-01-13",
    "2027-02-11",
    "2027-03-10",
    "2027-04-13",
    "2027-05-12",
    "2027-06-10",
    "2027-07-14",
    "2027-08-11",
    "2027-09-14",
    "2027-10-14",
    "2027-11-10",
    "2027-12-10",
)

# Official BEA Personal Income & Outlays (Core PCE) release dates (08:30 ET).
_PCE_DATES: tuple[str, ...] = (
    # 2025
    "2025-01-31",
    "2025-02-28",
    "2025-03-28",
    "2025-04-24",
    "2025-05-30",
    "2025-06-27",
    "2025-07-31",
    "2025-08-29",
    "2025-09-26",
    "2025-12-05",
    # 2026
    "2026-01-22",
    "2026-02-20",
    "2026-03-13",
    "2026-04-09",
    "2026-04-30",
    "2026-05-28",
    "2026-06-25",
    "2026-07-30",
    "2026-08-26",
    "2026-09-30",
    "2026-10-29",
    "2026-11-25",
    "2026-12-23",
    # 2027
    "2027-01-28",
    "2027-02-26",
    "2027-03-31",
    "2027-04-29",
    "2027-05-27",
    "2027-06-25",
    "2027-07-29",
    "2027-08-25",
    "2027-09-30",
    "2027-10-28",
    "2027-11-24",
    "2027-12-23",
)

# Official BLS Employment Situation (Nonfarm Payrolls / NFP) release dates (08:30 ET).
_NFP_DATES: tuple[str, ...] = (
    # 2025
    "2025-01-10",
    "2025-02-07",
    "2025-03-07",
    "2025-04-04",
    "2025-05-02",
    "2025-06-06",
    "2025-07-03",
    "2025-08-01",
    "2025-09-05",
    "2025-11-07",
    "2025-11-20",
    "2025-12-05",
    # 2026
    "2026-01-09",
    "2026-02-11",
    "2026-03-06",
    "2026-04-03",
    "2026-05-08",
    "2026-06-05",
    "2026-07-02",
    "2026-08-07",
    "2026-09-04",
    "2026-10-02",
    "2026-11-06",
    "2026-12-04",
    # 2027
    "2027-01-08",
    "2027-02-05",
    "2027-03-05",
    "2027-04-02",
    "2027-05-07",
    "2027-06-04",
    "2027-07-02",
    "2027-08-06",
    "2027-09-03",
    "2027-10-08",
    "2027-11-05",
    "2027-12-03",
)


def _build_schedule() -> tuple[tuple[datetime, date, MacroEventCode], ...]:
    entries: list[tuple[datetime, date, MacroEventCode]] = []
    groups: tuple[tuple[MacroEventCode, tuple[str, ...]], ...] = (
        ("FOMC", _FOMC_DATES),
        ("CPI", _CPI_DATES),
        ("PCE", _PCE_DATES),
        ("NFP", _NFP_DATES),
    )
    for code, iso_dates in groups:
        _, et_time, _, _ = _EVENT_META[code]
        for raw_iso in iso_dates:
            ev_date = date.fromisoformat(raw_iso)
            release_ny = datetime.combine(ev_date, et_time, tzinfo=NEW_YORK)
            release_utc = release_ny.astimezone(UTC)
            entries.append((release_utc, ev_date, code))
    entries.sort(key=lambda item: (item[0], item[2]))
    return tuple(entries)


US_MACRO_SCHEDULE: tuple[tuple[datetime, date, MacroEventCode], ...] = _build_schedule()


def _format_summary(
    *,
    now_utc: datetime,
    release_utc: datetime,
    ev_date: date,
    et_time: time,
    verb: str,
) -> str:
    et_hhmm = et_time.strftime("%H:%M")
    utc_hhmm = release_utc.strftime("%H:%M")
    now_ny_date = now_utc.astimezone(NEW_YORK).date()
    day_diff = (ev_date - now_ny_date).days

    if release_utc <= now_utc:
        prefix = f"今日已{verb}" if day_diff == 0 else f"刚{verb}"
        return f"{prefix} · 美东 {et_hhmm}（UTC {utc_hhmm}）· 宏观日历"
    else:
        if day_diff <= 0:
            countdown = "今日"
        elif day_diff == 1:
            countdown = "明日"
        else:
            countdown = f"T+{day_diff}日"
        return f"{countdown} · 美东 {et_hhmm}（UTC {utc_hhmm}）{verb} · 宏观日历"


def upcoming_macro_calendar_events(
    now_utc: datetime,
    *,
    window_hours: int = 72,
    min_upcoming: int = 2,
) -> list[dict[str, Any]]:
    """Return deterministic US Tier-1 macro events in `[now - 12h, now + window_hours]`.

    If fewer than `min_upcoming` scheduled releases fall within that window, pads with the
    next upcoming Tier-1 releases strictly after `now + window_hours` (tagged `"upcoming"`
    instead of `"within_72h"`). Deterministic negative IDs start at `-10001`.
    """
    ref_utc = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)

    eff_window_hours = max(0, int(window_hours))
    eff_min_upcoming = max(0, int(min_upcoming))
    win_start = ref_utc - timedelta(hours=12)
    win_end = ref_utc + timedelta(hours=eff_window_hours)

    selected: list[tuple[datetime, date, MacroEventCode, MacroWindowTag]] = []
    after_window: list[tuple[datetime, date, MacroEventCode]] = []

    for release_utc, ev_date, code in US_MACRO_SCHEDULE:
        if win_start <= release_utc <= win_end:
            selected.append((release_utc, ev_date, code, "within_72h"))
        elif release_utc > win_end:
            after_window.append((release_utc, ev_date, code))
        else:
            pass

    if len(selected) < eff_min_upcoming:
        needed = eff_min_upcoming - len(selected)
        for release_utc, ev_date, code in after_window[:needed]:
            selected.append((release_utc, ev_date, code, "upcoming"))
    else:
        pass

    out: list[dict[str, Any]] = []
    for idx, (release_utc, ev_date, code, window_tag) in enumerate(selected):
        title, et_time, pillar, verb = _EVENT_META[code]
        published_iso = release_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
        expires_iso = (
            (release_utc + timedelta(hours=24)).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
        summary = _format_summary(
            now_utc=ref_utc,
            release_utc=release_utc,
            ev_date=ev_date,
            et_time=et_time,
            verb=verb,
        )
        out.append(
            {
                "id": -10001 - idx,
                "event_code": code,
                "title": title,
                "summary": summary,
                "published_at": published_iso,
                "expires_at": expires_iso,
                "pillar": pillar,
                "window_tag": window_tag,
            }
        )
    return out


_CALENDAR_MARKERS: frozenset[str] = frozenset(
    {
        "calendar",
        "macro calendar",
        "longbridge calendar",
        "美东日程",
        "美东宏观日程",
        "长桥日程",
        "长桥宏观日程",
    }
)

# Strict positive allowlist ONLY (no denylist regex): Tier-1 & Tier-2 US macro catalysts.
_TIER1_OR_TIER2_ALLOWLIST_RE: tuple[re.Pattern[str], ...] = (
    # Tier 1: FOMC / Fed Rate / Powell
    re.compile(r"(?<![A-Za-z0-9])fomc(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"联邦公开市场|利率决议|美联储利率|联邦基金利率|美东.*利率"),
    re.compile(
        r"\bfed(?:eral)?\s+(?:funds\s+)?(?:rate|interest\s+rate|policy\s+rate|decision)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![A-Za-z0-9])powell(?![A-Za-z0-9])|鲍威尔", re.IGNORECASE),
    # Tier 1: Inflation (CPI / PCE)
    re.compile(r"(?<![A-Za-z0-9])cpi(?![A-Za-z0-9])|消费者物价", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])pce(?![A-Za-z0-9])|个人消费支出", re.IGNORECASE),
    # Tier 1: Labor (NFP / Nonfarm / Payrolls / Unemployment / Claims / JOLTS)
    re.compile(
        r"(?<![A-Za-z0-9])(?:nfp|non-?farm|payrolls?)(?![A-Za-z0-9])|非农",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![A-Za-z0-9])unemployment(?:\s+rate)?(?![A-Za-z0-9])|失业率", re.IGNORECASE),
    re.compile(
        r"(?<![A-Za-z0-9])(?:initial\s+)?jobless\s+claims(?![A-Za-z0-9])|初请失业金|续请失业金",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![A-Za-z0-9])jolts(?![A-Za-z0-9])|职位空缺", re.IGNORECASE),
    # Tier 1: Growth / Activity (GDP / ISM / Retail Sales)
    re.compile(r"(?<![A-Za-z0-9])gdp(?![A-Za-z0-9])|国内生产总值", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])ism(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"\bretail\s+sales\b|零售销售", re.IGNORECASE),
    # Tier 2: PPI / UMich / Housing / Durable Goods
    re.compile(r"(?<![A-Za-z0-9])ppi(?![A-Za-z0-9])|生产者物价", re.IGNORECASE),
    re.compile(
        r"(?<![A-Za-z0-9])umich(?![A-Za-z0-9])|michigan\s+consumer(?:\s+sentiment)?"
        r"|密歇根.*消费者信心|密歇根大学",
        re.IGNORECASE,
    ),
    re.compile(r"\bhousing\s+starts\b|新屋开工", re.IGNORECASE),
    re.compile(r"\bbuilding\s+permits\b|营建许可", re.IGNORECASE),
    re.compile(r"\b(?:existing|new)\s+home\s+sales\b|成屋销售|新屋销售", re.IGNORECASE),
    re.compile(r"\bdurable\s+goods(?:\s+orders)?\b|耐用品订单", re.IGNORECASE),
)


def is_macro_calendar_brief(
    tags: Sequence[str] = (),
    source_name: str | None = None,
) -> bool:
    """Return True when tags or source_name identify a scheduled calendar feed item."""
    if source_name is not None and source_name.strip().lower() in _CALENDAR_MARKERS:
        return True
    else:
        pass
    for raw_tag in tags:
        if raw_tag.strip().lower() in _CALENDAR_MARKERS:
            return True
        else:
            pass
    return False


def is_tier1_or_tier2_macro_catalyst(
    title: str,
    tags: Sequence[str] = (),
) -> bool:
    """Strict Tier-1/2 US macro event allowlist (zero denylist regex).

    Tier 1: FOMC / Fed Rate / Powell / CPI / NFP / Nonfarm / Payrolls / Unemployment /
            PCE / GDP / ISM / Retail Sales / Initial Jobless Claims / JOLTS.
    Tier 2: PPI / UMich / Michigan Consumer Sentiment / Housing Starts / Building Permits /
            Existing/New Home Sales / Durable Goods.

    Non-matching Treasury auction minutiae and other low-signal releases return False.
    For calendar feeds (`is_macro_calendar_brief(tags, source_name)`), callers filter
    through this helper while preserving non-calendar macro news briefs.
    """
    cleaned = title.strip()
    if not cleaned:
        return False
    else:
        pass
    for pat in _TIER1_OR_TIER2_ALLOWLIST_RE:
        if pat.search(cleaned) is not None:
            return True
        else:
            pass
    # Keep unused parameter semantic-ready for explicit canonical event-code tags only.
    canonical_tags = {
        "fomc",
        "cpi",
        "nfp",
        "pce",
        "gdp",
        "ism",
        "jolts",
        "ppi",
        "umich",
    }
    for raw_tag in tags:
        if raw_tag.strip().lower() in canonical_tags:
            return True
        else:
            pass
    return False


def third_friday_of_month(year: int, month: int) -> date:
    """Return the monthly US equity options expiration date (3rd Friday of `year`-`month`)."""
    first = date(year, month, 1)
    days_until_friday = (4 - first.weekday()) % 7
    return first + timedelta(days=days_until_friday + 14)


def list_macro_calendar_with_opex(
    ref_date: date,
    *,
    days_back: int = 14,
    days_ahead: int = 90,
) -> list[dict[str, Any]]:
    """Return sorted US Tier-1 macro dates (FOMC/CPI/PCE/NFP) plus 3rd-Friday monthly OpEx.

    Pure zero-I/O function bounded to `[ref_date - days_back, ref_date + days_ahead]`.
    """
    eff_back = max(0, int(days_back))
    eff_ahead = max(0, int(days_ahead))
    start_day = ref_date - timedelta(days=eff_back)
    end_day = ref_date + timedelta(days=eff_ahead)

    items: list[tuple[date, str, dict[str, Any]]] = []
    for release_utc, ev_date, code in US_MACRO_SCHEDULE:
        if start_day <= ev_date <= end_day:
            title, et_time, pillar, _verb = _EVENT_META[code]
            items.append(
                (
                    ev_date,
                    code,
                    {
                        "date": ev_date.isoformat(),
                        "event_code": code,
                        "title": title,
                        "release_time_et": et_time.strftime("%H:%M"),
                        "published_at": release_utc.isoformat(timespec="seconds").replace(
                            "+00:00", "Z"
                        ),
                        "pillar": pillar,
                        "is_quarterly_opex": False,
                        "days_from_ref": (ev_date - ref_date).days,
                    },
                )
            )
        else:
            pass

    cur_year, cur_month = start_day.year, start_day.month
    end_ym = (end_day.year, end_day.month)
    while (cur_year, cur_month) <= end_ym:
        opex_day = third_friday_of_month(cur_year, cur_month)
        if start_day <= opex_day <= end_day:
            is_quarterly = cur_month in (3, 6, 9, 12)
            release_ny = datetime.combine(opex_day, time(16, 0), tzinfo=NEW_YORK)
            release_utc = release_ny.astimezone(UTC)
            items.append(
                (
                    opex_day,
                    "OPEX",
                    {
                        "date": opex_day.isoformat(),
                        "event_code": "OPEX",
                        "title": (
                            "美股季度期权到期日（三巫日 OpEx）"
                            if is_quarterly
                            else "美股月度期权到期日（OpEx）"
                        ),
                        "release_time_et": "16:00",
                        "published_at": release_utc.isoformat(timespec="seconds").replace(
                            "+00:00", "Z"
                        ),
                        "pillar": "vol",
                        "is_quarterly_opex": is_quarterly,
                        "days_from_ref": (opex_day - ref_date).days,
                    },
                )
            )
        else:
            pass
        if cur_month == 12:
            cur_year += 1
            cur_month = 1
        else:
            cur_month += 1

    items.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in items]
