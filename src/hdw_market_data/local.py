"""Local market input parsing, preserving observations for downstream validation."""
import pandas as pd


def load_live_csv(path):
    """Read timestamp/close CSVs without sorting, filling or localizing timestamps.

    Timestamps must use a uniform ISO8601 offset or be uniformly naive. Invalid
    timestamps and nonnumeric closes fail; duplicates, gaps and nonfinite prices
    remain available to the consumer's validation policy.
    """
    raw = pd.read_csv(path, usecols=['timestamp', 'close'], skip_blank_lines=False)
    index = pd.DatetimeIndex(pd.to_datetime(raw['timestamp'], format='ISO8601'))
    if index.hasnans:
        raise ValueError('Live timestamps must not be missing/NaT')
    close = pd.to_numeric(raw['close'], errors='raise')
    return pd.DataFrame({'close': close.array.copy()}, index=index)
