"""UTC cutoffs and exact calendar return windows shared by market consumers."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd


def utc_as_of(as_of=None):
    stamp = pd.Timestamp(datetime.now(timezone.utc) if as_of is None else as_of)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC").to_pydatetime()


def completed_date(as_of):
    return pd.Timestamp(utc_as_of(as_of)).normalize() - pd.Timedelta(days=1)


def daily_close(frame):
    close = frame["close"].copy()
    close.index = pd.to_datetime(close.index, utc=True).normalize()
    return close[~close.index.duplicated(keep="last")].sort_index()


def calendar_window(frame, days, observation_date):
    """Reindex to the exact intended window; absent days stay NaN."""
    result = frame.copy()
    result.index = pd.to_datetime(result.index, utc=True).normalize()
    result = result[~result.index.duplicated(keep="last")].sort_index()
    end = pd.Timestamp(utc_as_of(observation_date)).normalize()
    return result.reindex(pd.date_range(end=end, periods=days, freq="D"))


def valid_prices(frame):
    values = frame.reindex(columns=['open', 'high', 'low', 'close']).apply(pd.to_numeric, errors='coerce')
    return bool(not frame.attrs.get('invalid_daily_input', False) and len(values) and np.isfinite(values.to_numpy()).all() and (values > 0).all().all()
                and (values.high >= values[['open', 'close', 'low']].max(axis=1)).all()
                and (values.low <= values[['open', 'close', 'high']].min(axis=1)).all())


def aligned_return(candidate, benchmark, periods, observation_date):
    """Return (asset %, benchmark %, difference) or None for an invalid day."""
    if periods < 1:
        raise ValueError("periods must be positive")
    end = pd.Timestamp(utc_as_of(observation_date)).normalize()
    grid = pd.date_range(end=end, periods=periods + 1, freq="D")
    values = []
    for frame in (candidate, benchmark):
        close = pd.to_numeric(daily_close(frame).reindex(grid), errors="coerce")
        if not (np.isfinite(close).all() and (close > 0).all()):
            return None
        values.append((float(close.iloc[-1]) / float(close.iloc[0]) - 1) * 100)
    return values[0], values[1], values[0] - values[1]
