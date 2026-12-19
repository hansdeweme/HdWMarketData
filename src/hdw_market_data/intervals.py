"""Exact fixed intervals; calendar frequencies are deliberately unsupported."""
import pandas as pd

_DURATIONS = {"15m": pd.Timedelta(minutes=15), "1h": pd.Timedelta(hours=1),
              "1d": pd.Timedelta(days=1)}


def normalize_interval(interval: str) -> str:
    value = str(interval).strip()
    if value not in _DURATIONS:
        raise ValueError(f"Unsupported interval {interval!r}; use 15m, 1h or 1d")
    return value


def interval_to_timedelta(interval: str) -> pd.Timedelta:
    return _DURATIONS[normalize_interval(interval)]
