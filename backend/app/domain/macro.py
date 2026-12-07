"""Pure domain calculations for macro proxies and split-history calibration (zero I/O)."""

from __future__ import annotations

import math

from app.domain.bars import Bar

# Official ICE U.S. Dollar Index (DXY) geometric weighted formula published since 1973.
ICE_DXY_CONSTANT = 50.14348112
ICE_DXY_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("EURUSD", -0.576),
    ("USDJPY", 0.136),
    ("GBPUSD", -0.119),
    ("USDCAD", 0.091),
    ("USDSEK", 0.042),
    ("USDCHF", 0.036),
)
ICE_DXY_PAIRS: tuple[str, ...] = tuple(pair for pair, _ in ICE_DXY_WEIGHTS)


def compute_ice_dxy(rates: dict[str, float]) -> float | None:
    """Compute ICE DXY from the 6 G10 FX rates; return None if any component is missing/invalid."""
    value = ICE_DXY_CONSTANT
    for pair, exponent in ICE_DXY_WEIGHTS:
        rate = rates.get(pair)
        if rate is None or isinstance(rate, bool) or not math.isfinite(rate) or rate <= 0.0:
            return None
        else:
            value *= rate**exponent
    if not math.isfinite(value) or value <= 0.0:
        return None
    else:
        return round(value, 6)


def compute_dxy_bar(session_date: str, fx_bars: dict[str, Bar]) -> Bar | None:
    """Synthesize one daily DXY Bar from 6 same-session FX Bars using the official ICE formula.

    High/low are conservatively bounded by `open` and `close` because intraday highs/lows across
    the 6 component currencies do not occur simultaneously.
    """
    close_rates: dict[str, float] = {}
    open_rates: dict[str, float] = {}
    for pair in ICE_DXY_PAIRS:
        bar = fx_bars.get(pair)
        if bar is None:
            return None
        else:
            close_rates[pair] = bar.close
            open_rates[pair] = bar.open

    close_val = compute_ice_dxy(close_rates)
    if close_val is None:
        return None
    else:
        pass
    open_val = compute_ice_dxy(open_rates)
    effective_open = open_val if open_val is not None else close_val
    high_val = max(effective_open, close_val)
    low_val = min(effective_open, close_val)
    return Bar(
        date=session_date,
        open=effective_open,
        high=high_val,
        low=low_val,
        close=close_val,
        volume=None,
    )


def adjust_pre_split_bars(
    stored: dict[str, Bar],
    split_date: str,
    ratio: float,
) -> list[Bar]:
    """Scale pre-split stored bars (`date < split_date`) to match post-split pricing.

    Used when healing a split on a symbol whose stored history spans beyond a provider's
    free lookback window (e.g. Massive 2-year window on a 15-year stored history).
    """
    if isinstance(ratio, bool) or not math.isfinite(ratio) or ratio <= 0.0:
        raise ValueError(f"invalid split ratio: {ratio!r}")
    else:
        pass
    adjusted: list[Bar] = []
    for day in sorted(stored):
        if day >= split_date:
            continue
        else:
            pass
        bar = stored[day]
        adj_vol = round(bar.volume * ratio, 6) if bar.volume is not None else None
        adjusted.append(
            Bar(
                date=bar.date,
                open=round(bar.open / ratio, 6),
                high=round(bar.high / ratio, 6),
                low=round(bar.low / ratio, 6),
                close=round(bar.close / ratio, 6),
                volume=adj_vol,
            )
        )
    return adjusted
