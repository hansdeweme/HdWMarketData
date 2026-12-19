"""Completed US market sessions from observed hourly bars (no weekend grid)."""
import math
import pandas as pd

from .market_dates import utc_as_of


def session_close_minutes(day, key):
    # Scheduled US early closes: day after Thanksgiving, Christmas Eve,
    # and the weekday preceding Independence Day (closed days have no bars).
    early = ((day.month == 11 and day.weekday() == 4 and 23 <= day.day <= 29)
             or (day.month, day.day) in {(12, 24), (7, 3)})
    return (780 if early else 960) + (15 if key == 'vix' else 0)


def completed_session_metrics(frame, key, *, as_of):
    if frame is None or frame.empty or 'close' not in frame:
        return {}
    cutoff = pd.Timestamp(utc_as_of(as_of)).tz_convert('America/New_York')
    close = pd.to_numeric(frame['close'], errors='coerce').copy()
    close.index = pd.to_datetime(close.index, utc=True).tz_convert('America/New_York')
    close = close[~close.index.duplicated(keep='last')].sort_index()
    close = close[(close.index <= cutoff) & close.map(math.isfinite) & (close > 0)]
    # Only regular-session bars; never use pre/post-market or a current partial session.
    minutes = close.index.hour * 60 + close.index.minute
    ends = pd.Index([session_close_minutes(day, key) for day in close.index])
    close = close[(close.index.weekday < 5) & (minutes >= 570) & (minutes <= ends)]
    days = close.index.normalize()
    complete_today = cutoff.hour * 60 + cutoff.minute >= session_close_minutes(cutoff, key)
    close = close[(days < cutoff.normalize()) | ((days == cutoff.normalize()) & complete_today)]
    sessions = close.groupby(close.index.normalize()).last()
    if sessions.empty:
        return {}
    def change(n):
        return round(100 * (float(sessions.iloc[-1]) / float(sessions.iloc[-n-1]) - 1), 2) if len(sessions) > n else None
    if key == 'spx':
        return {'spx_return_5_sessions': change(5), 'spx_return_20_sessions': change(20),
                'spx_latest_session_date': sessions.index[-1].date().isoformat()}
    return {'vix_latest_session_close': float(sessions.iloc[-1]), 'vix_change_5_sessions': change(5),
            'vix_latest_session_date': sessions.index[-1].date().isoformat()}
