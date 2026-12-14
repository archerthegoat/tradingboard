"""SEC EDGAR public JSON API adapter (official US GAAP filings, zero API key required).

Fair-access compliance:
- Requires `SEC_USER_AGENT` from environment (e.g. `TradingBoard/2.4 contact@example.com`).
  Never hardcodes a personal email or identity in source control.
- Paces all requests through `EdgarRateLimiter` (default 8 req/s, safely under SEC's 10 req/s cap).
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app.domain.edgar_facts import (
    CURATED_CONCEPTS,
    DEI_CONCEPTS,
    IFRS_20F_FORMS,
    SEC_FORMS,
    FinancialFact,
)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
DATA_BASE_URL = "https://data.sec.gov"
DEFAULT_RATE_PER_SEC = 8.0
ALLOWED_UNITS = frozenset({"USD", "shares", "USD/shares"})
NON_SEC_CIK = "NON_SEC"
NOT_APPLICABLE_FORM = "NOT_APPLICABLE"


class SecConfigError(RuntimeError):
    """Raised when `SEC_USER_AGENT` is missing or invalid."""


@dataclass(frozen=True)
class SubmissionSummary:
    cik: str
    entity_name: str | None
    sic: str | None
    sic_description: str | None
    latest_form: str | None
    latest_accn: str | None
    latest_filed: str | None
    is_ifrs_20f: bool


def user_agent() -> str:
    """Read required `SEC_USER_AGENT` from environment; never fall back to a repo constant."""
    raw = os.environ.get("SEC_USER_AGENT", "").strip()
    if not raw or len(raw) < 5:
        raise SecConfigError(
            "未配置 SEC_USER_AGENT（SEC EDGAR 要求提供应用名与联系邮箱，"
            "如 'TradingBoard/2.4 you@example.com'）"
        )
    else:
        return raw


def is_configured() -> bool:
    raw = os.environ.get("SEC_USER_AGENT", "").strip()
    return len(raw) >= 5


def format_cik(raw: int | str) -> str:
    digits = "".join(ch for ch in str(raw).strip() if ch.isdigit())
    if not digits:
        raise ValueError(f"无效 SEC CIK: {raw!r}")
    else:
        return digits.zfill(10)


class EdgarRateLimiter:
    """Thread-safe pacing limiter staying strictly under SEC's 10 req/s fair-access limit."""

    def __init__(
        self,
        rate_per_sec: float = DEFAULT_RATE_PER_SEC,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate_per_sec <= 0 or rate_per_sec > 10.0:
            raise ValueError("SEC EDGAR rate_per_sec must be in (0, 10]")
        else:
            pass
        self.rate_per_sec = float(rate_per_sec)
        self._clock = clock
        self._sleeper = sleeper
        self._next_allowed = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._next_allowed = 0.0

    def acquire(self) -> float:
        interval = 1.0 / self.rate_per_sec
        with self._lock:
            now = float(self._clock())
            if self._next_allowed <= now:
                wait = 0.0
                self._next_allowed = now + interval
            else:
                wait = self._next_allowed - now
                self._next_allowed = self._next_allowed + interval
        if wait > 0.0:
            self._sleeper(wait)
        else:
            pass
        return wait


RATE_LIMITER = EdgarRateLimiter()


def client(ua: str | None = None) -> httpx.Client:
    """Create an httpx client configured with the mandatory SEC `User-Agent` header."""
    resolved_ua = ua.strip() if ua is not None and ua.strip() else user_agent()
    return httpx.Client(
        base_url=DATA_BASE_URL,
        headers={
            "User-Agent": resolved_ua,
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
        },
        timeout=30.0,
    )


def parse_company_tickers(payload: object) -> dict[str, tuple[str, str]]:
    """Parse SEC `company_tickers.json` into `{SYMBOL: (cik10, title)}`.

    Preserves shared CIKs (e.g. `GOOG` and `GOOGL` both map to Alphabet's CIK) and adds
    dot/hyphen share-class aliases (`BRK.B` <-> `BRK-B`).
    """
    if not isinstance(payload, dict):
        raise ValueError("SEC company_tickers returned non-object JSON")
    else:
        pass
    out: dict[str, tuple[str, str]] = {}
    for entry in payload.values():
        if not isinstance(entry, dict):
            continue
        else:
            pass
        ticker_raw = entry.get("ticker")
        cik_raw = entry.get("cik_str")
        title_raw = entry.get("title")
        if not isinstance(ticker_raw, str) or cik_raw is None:
            continue
        else:
            pass
        sym = ticker_raw.strip().upper()
        if not sym:
            continue
        else:
            pass
        try:
            cik10 = format_cik(cik_raw)
        except ValueError:
            continue
        title = str(title_raw).strip() if title_raw is not None else ""
        out[sym] = (cik10, title)
        if "-" in sym:
            dot_alias = sym.replace("-", ".")
            if dot_alias not in out:
                out[dot_alias] = (cik10, title)
            else:
                pass
        elif "." in sym:
            dash_alias = sym.replace(".", "-")
            if dash_alias not in out:
                out[dash_alias] = (cik10, title)
            else:
                pass
        else:
            pass
    return out


def fetch_company_tickers(
    http: httpx.Client, *, limiter: EdgarRateLimiter | None = None
) -> dict[str, tuple[str, str]]:
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(TICKERS_URL)
    response.raise_for_status()
    return parse_company_tickers(response.json())


def parse_submissions(payload: object, *, fallback_cik: str | None = None) -> SubmissionSummary:
    """Parse SEC `/submissions/CIK{cik10}.json` for latest 10-K/10-Q accession and 20-F status."""
    if not isinstance(payload, dict):
        raise ValueError("SEC submissions returned non-object JSON")
    else:
        pass
    raw_cik = payload.get("cik") or fallback_cik
    if raw_cik is None:
        raise ValueError("SEC submissions missing CIK")
    else:
        pass
    cik10 = format_cik(raw_cik)
    entity_name = str(payload.get("name")).strip() if payload.get("name") else None
    sic = str(payload.get("sic")).strip() if payload.get("sic") else None
    sic_desc = str(payload.get("sicDescription")).strip() if payload.get("sicDescription") else None

    filings = payload.get("filings") if isinstance(payload.get("filings"), dict) else {}
    recent = filings.get("recent") if isinstance(filings.get("recent"), dict) else {}
    forms = recent.get("form") if isinstance(recent.get("form"), list) else []
    accns = recent.get("accessionNumber") if isinstance(recent.get("accessionNumber"), list) else []
    filed_dates = recent.get("filingDate") if isinstance(recent.get("filingDate"), list) else []

    count = min(len(forms), len(accns), len(filed_dates))
    latest_us: tuple[str, str, str] | None = None
    latest_foreign: tuple[str, str, str] | None = None
    for idx in range(count):
        form = str(forms[idx]).strip().upper()
        accn = str(accns[idx]).strip()
        filed = str(filed_dates[idx]).strip()[:10]
        if not accn or len(filed) != 10:
            continue
        else:
            pass
        if form in SEC_FORMS:
            cand = (filed, accn, form)
            if latest_us is None or (cand[0], cand[1]) > (latest_us[0], latest_us[1]):
                latest_us = cand
            else:
                pass
        elif form in IFRS_20F_FORMS:
            cand = (filed, accn, form)
            if latest_foreign is None or (cand[0], cand[1]) > (
                latest_foreign[0],
                latest_foreign[1],
            ):
                latest_foreign = cand
            else:
                pass
        else:
            pass

    if latest_us is not None:
        return SubmissionSummary(
            cik=cik10,
            entity_name=entity_name,
            sic=sic,
            sic_description=sic_desc,
            latest_form=latest_us[2],
            latest_accn=latest_us[1],
            latest_filed=latest_us[0],
            is_ifrs_20f=False,
        )
    else:
        return SubmissionSummary(
            cik=cik10,
            entity_name=entity_name,
            sic=sic,
            sic_description=sic_desc,
            latest_form=latest_foreign[2] if latest_foreign is not None else None,
            latest_accn=None,
            latest_filed=latest_foreign[0] if latest_foreign is not None else None,
            is_ifrs_20f=latest_foreign is not None,
        )


def fetch_submissions(
    http: httpx.Client,
    cik: str,
    *,
    limiter: EdgarRateLimiter | None = None,
) -> SubmissionSummary:
    cik10 = format_cik(cik)
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(f"/submissions/CIK{cik10}.json")
    response.raise_for_status()
    return parse_submissions(response.json(), fallback_cik=cik10)


def parse_company_facts(
    symbol: str,
    cik: str,
    payload: object,
    *,
    concepts: frozenset[str] = CURATED_CONCEPTS,
) -> list[FinancialFact]:
    """Parse SEC `/api/xbrl/companyfacts/CIK{cik10}.json` into curated `FinancialFact` rows."""
    if not isinstance(payload, dict):
        raise ValueError("SEC companyfacts returned non-object JSON")
    else:
        pass
    cik10 = format_cik(cik)
    facts_root = payload.get("facts") if isinstance(payload.get("facts"), dict) else {}
    us_gaap = facts_root.get("us-gaap") if isinstance(facts_root.get("us-gaap"), dict) else {}
    dei = facts_root.get("dei") if isinstance(facts_root.get("dei"), dict) else {}
    out: list[FinancialFact] = []
    sym_upper = symbol.strip().upper()

    for concept, node in us_gaap.items():
        if concept not in concepts or not isinstance(node, dict):
            continue
        else:
            pass
        units = node.get("units") if isinstance(node.get("units"), dict) else {}
        for unit, rows in units.items():
            if unit not in ALLOWED_UNITS or not isinstance(rows, list):
                continue
            else:
                pass
            for entry in rows:
                if not isinstance(entry, dict):
                    continue
                else:
                    pass
                form = str(entry.get("form") or "").strip().upper()
                if form not in SEC_FORMS:
                    continue
                else:
                    pass
                raw_val = entry.get("val")
                if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                    continue
                else:
                    pass
                val = float(raw_val)
                if not math.isfinite(val):
                    continue
                else:
                    pass
                end_raw = str(entry.get("end") or "").strip()[:10]
                filed_raw = str(entry.get("filed") or "").strip()[:10]
                accn_raw = str(entry.get("accn") or "").strip()
                start_raw = str(entry.get("start") or "").strip()[:10]
                if len(end_raw) != 10 or len(filed_raw) != 10 or not accn_raw:
                    continue
                else:
                    pass
                out.append(
                    FinancialFact(
                        symbol=sym_upper,
                        cik=cik10,
                        taxonomy="us-gaap",
                        concept=concept,
                        start_date=start_raw if len(start_raw) == 10 else "",
                        end_date=end_raw,
                        value=val,
                        unit=unit,
                        form=form,
                        accn=accn_raw,
                        filed=filed_raw,
                    )
                )

    # Parse curated `dei` instant cover-page concepts (e.g. `EntityCommonStockSharesOutstanding`).
    # Group by `(concept, end_date, accn)` BEFORE returning so multi-class filings with >1 distinct
    # share-class value on the same cover page are dropped fail-closed instead of collapsing onto a
    # single SQLite PK row (`symbol, taxonomy, concept, start_date, end_date, unit, accn`).
    dei_wanted = concepts & DEI_CONCEPTS
    for concept, node in dei.items():
        if concept not in dei_wanted or not isinstance(node, dict):
            continue
        else:
            pass
        units = node.get("units") if isinstance(node.get("units"), dict) else {}
        rows = units.get("shares")
        if not isinstance(rows, list):
            continue
        else:
            pass
        buckets: dict[tuple[str, str], list[tuple[float, str, str]]] = {}
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            else:
                pass
            form = str(entry.get("form") or "").strip().upper()
            if form not in SEC_FORMS:
                continue
            else:
                pass
            raw_val = entry.get("val")
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                continue
            else:
                pass
            val = float(raw_val)
            if not math.isfinite(val):
                continue
            else:
                pass
            end_raw = str(entry.get("end") or "").strip()[:10]
            filed_raw = str(entry.get("filed") or "").strip()[:10]
            accn_raw = str(entry.get("accn") or "").strip()
            if len(end_raw) != 10 or len(filed_raw) != 10 or not accn_raw or end_raw > filed_raw:
                continue
            else:
                pass
            buckets.setdefault((end_raw, accn_raw), []).append((val, form, filed_raw))

        for (end_raw, accn_raw), bucket_entries in buckets.items():
            distinct_vals = {v for v, _, _ in bucket_entries}
            if len(distinct_vals) != 1:
                continue
            else:
                pass
            only_val = next(iter(distinct_vals))
            if only_val <= 0.0:
                continue
            else:
                pass
            # Keep latest `(filed, form)` metadata when identical values duplicate.
            _, best_form, best_filed = max(bucket_entries, key=lambda item: (item[2], item[1]))
            out.append(
                FinancialFact(
                    symbol=sym_upper,
                    cik=cik10,
                    taxonomy="dei",
                    concept=concept,
                    start_date="",
                    end_date=end_raw,
                    value=only_val,
                    unit="shares",
                    form=best_form,
                    accn=accn_raw,
                    filed=best_filed,
                )
            )
    return out


def fetch_company_facts(
    http: httpx.Client,
    symbol: str,
    cik: str,
    *,
    limiter: EdgarRateLimiter | None = None,
    concepts: frozenset[str] = CURATED_CONCEPTS,
) -> list[FinancialFact]:
    cik10 = format_cik(cik)
    bucket = RATE_LIMITER if limiter is None else limiter
    bucket.acquire()
    response = http.get(f"/api/xbrl/companyfacts/CIK{cik10}.json")
    response.raise_for_status()
    return parse_company_facts(symbol, cik10, response.json(), concepts=concepts)
