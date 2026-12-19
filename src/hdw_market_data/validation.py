"""Validate observed grids without sorting, filling or trimming input frames."""
from datetime import datetime

import numpy as np
import pandas as pd

from .intervals import interval_to_timedelta, normalize_interval
from .models import DataSourceStatus, utc_timestamp


def validate_candle_grid(
    frame: pd.DataFrame,
    *,
    interval: str,
    as_of: datetime | None = None,
    required_periods: int | None = None,
    provider: str = "unknown",
    market_metadata=None,
    expected_schedule=None,
) -> DataSourceStatus:
    """Classify exact observations; future/incomplete candles are invalid.

    Without as_of, recency is unknown and contiguous history is anchored at the
    latest observation. With as_of, it is anchored at the latest completed open.
    Explicit equity policy requires a caller-owned bar-open/close schedule with
    coverage and provenance. Elapsed scheduled closes do not prove final data
    publication or historical availability. No schedule means exploration only.
    """
    interval = normalize_interval(interval)
    step = interval_to_timedelta(interval)
    asset_class = (market_metadata or {}).get('asset_class')
    if asset_class not in (None, 'crypto', 'equity'):
        raise ValueError('An explicit supported market validation policy is required')
    equity = asset_class == 'equity'
    if equity and (expected_schedule is None or as_of is None):
        raise ValueError('Equity temporal quality and completion are unavailable without an explicit schedule and as_of')
    if not equity and expected_schedule is not None:
        raise ValueError('A session schedule requires an explicit equity policy')
    if required_periods is not None and (isinstance(required_periods, bool) or
                                        not isinstance(required_periods, int) or required_periods < 1):
        raise ValueError("required_periods must be a positive integer")
    expected = utc_timestamp(as_of).floor(step) - step if as_of is not None else None
    scheduled = None
    if equity:
        if (market_metadata.get('timestamp_meaning') != 'bar_open' or
                market_metadata.get('calendar') not in (None, expected_schedule.get('calendar'))):
            raise ValueError('Equity validation requires bar_open timestamps and a matching calendar')
        # Caller supplies authoritative bar opens/closes, including shortened
        # final bars. No holiday inference or fixed-hour alignment is applied.
        if (expected_schedule.get('interval') != interval or
                not expected_schedule.get('calendar') or not expected_schedule.get('source')):
            raise ValueError('Schedule requires matching interval, calendar identity and provenance')
        cutoff = utc_timestamp(as_of)
        start = utc_timestamp(expected_schedule['coverage_start_utc'])
        end = utc_timestamp(expected_schedule['coverage_end_utc'])
        if not start < end or not start <= cutoff <= end:
            raise ValueError('Schedule coverage must include as_of')
        scheduled = expected_schedule['bars']
        if (not isinstance(scheduled, pd.DataFrame) or
                not isinstance(scheduled.index, pd.DatetimeIndex) or scheduled.index.tz is None or
                scheduled.index.hasnans or not scheduled.index.is_unique or
                not scheduled.index.is_monotonic_increasing or 'close_utc' not in scheduled):
            raise ValueError('Schedule requires unique ordered aware opens and close_utc')
        opens = scheduled.index.tz_convert('UTC')
        closes = pd.DatetimeIndex(scheduled['close_utc'])
        if (closes.tz is None or closes.hasnans or not closes.is_monotonic_increasing or
                bool((closes <= opens).any()) or bool((opens < start).any()) or
                bool((opens >= end).any()) or bool((closes > end).any())):
            raise ValueError('Schedule bar bounds must be aware and inside its coverage')
        scheduled = opens[closes <= cutoff]
        if required_periods is not None and len(scheduled) < required_periods:
            raise ValueError('Schedule coverage has fewer completed bars than required_periods')
        expected = scheduled[-1] if len(scheduled) else None
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("frame must be a pandas DataFrame")
    fields = dict(provider=provider, interval=interval, rows=len(frame), expected_latest_utc=expected)
    if len(frame) == 0:
        return DataSourceStatus(status="MISSING", **fields)
    index = frame.index
    if not isinstance(index, pd.DatetimeIndex) or index.tz is None:
        return DataSourceStatus(status="INVALID_DATA", error="Index must be a timezone-aware DatetimeIndex", **fields)
    index = index.tz_convert("UTC")
    dates = index.dropna().unique().sort_values()
    first, latest = (dates[0], dates[-1]) if len(dates) else (None, None)
    missing = ((scheduled[(scheduled >= first) & (scheduled <= latest)].difference(dates)
                if equity else pd.date_range(first, latest, freq=step).difference(dates))
               if len(dates) else pd.DatetimeIndex([], tz="UTC"))
    anchor = expected if expected is not None else latest
    contiguous = 0
    if equity:
        for stamp in reversed(scheduled):
            if stamp not in dates:
                break
            contiguous += 1
    else:
        for stamp in reversed(dates):
            if stamp != anchor - step * contiguous:
                break
            contiguous += 1
    invalid = (index.hasnans or index.has_duplicates or not index.is_monotonic_increasing or
               (not index.isin(scheduled).all() if equity else not index.equals(index.floor(step))) or
               (expected is not None and bool((index > expected).any())) or
               bool(frame.attrs.get("invalid_daily_input", False)) or not frame.columns.is_unique)
    columns = ["open", "high", "low", "close"]
    if not frame.columns.is_unique or not set(columns).issubset(frame.columns):
        invalid = True
    else:
        prices = frame[columns].apply(pd.to_numeric, errors="coerce")
        invalid |= not (np.isfinite(prices.to_numpy(dtype=float)).all() and
                        (equity or (prices > 0).all().all()))
        invalid |= bool(((prices.high < prices[["open", "close", "low"]].max(axis=1)) |
                         (prices.low > prices[["open", "close", "high"]].min(axis=1))).any())
        if "volume" in frame:
            volume = pd.to_numeric(frame.volume, errors="coerce")
            if equity:
                # Missing equity/index volume is allowed, malformed values are not.
                invalid |= bool((frame.volume.notna() & volume.isna()).any())
                volume = volume.dropna()
            invalid |= not (np.isfinite(volume.to_numpy(dtype=float)).all() and (volume >= 0).all())
    stale = bool(latest is not None and expected is not None and latest < expected)
    status = ("INVALID_DATA" if invalid else "GAPPED" if len(missing) else "STALE" if stale else
              "SHORT_HISTORY" if required_periods is not None and contiguous < required_periods else "OK")
    return DataSourceStatus(status=status, first_available_utc=first, latest_available_utc=latest,
                            latest_timestamp_utc=latest, missing_internal_timestamps=tuple(missing),
                            contiguous_count=contiguous, stale=stale, **fields)
