"""Observation envelopes with immutable metadata and defensive frame access."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType

import pandas as pd

from .intervals import normalize_interval

STATUS_VALUES = frozenset({"OK", "SHORT_HISTORY", "GAPPED", "STALE",
                           "INVALID_DATA", "MISSING", "ERROR"})


def utc_timestamp(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError("Timestamp must be timezone-aware")
    return stamp.tz_convert("UTC")


def _label(value, *, upper=False):
    value = str(value).strip()
    if not value:
        raise ValueError("Metadata labels must not be empty")
    return value.upper() if upper else value.lower()


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    return deepcopy(value)


@dataclass(frozen=True, init=False)
class CandleSeries:
    asset: str
    market: str
    provider: str
    interval: str
    _frame: pd.DataFrame = field(repr=False, compare=False)
    as_of_utc: datetime | None = None

    def __init__(self, asset, market, provider, interval, frame, as_of_utc=None):
        if not isinstance(frame, pd.DataFrame):
            raise TypeError("frame must be a pandas DataFrame")
        for name, value in (("asset", _label(asset, upper=True)),
                            ("market", _label(market, upper=True)),
                            ("provider", _label(provider)),
                            ("interval", normalize_interval(interval)),
                            ("_frame", frame.copy(deep=True)),
                            ("as_of_utc", utc_timestamp(as_of_utc) if as_of_utc is not None else None)):
            object.__setattr__(self, name, value)

    @property
    def frame(self):
        return self._frame.copy(deep=True)

    @property
    def rows(self):
        return len(self._frame)

    def _bound(self, method):
        index = self._frame.index
        if not isinstance(index, pd.DatetimeIndex) or index.tz is None or index.dropna().empty:
            return None
        return getattr(index, method)().tz_convert("UTC")

    @property
    def start_utc(self):
        return self._bound("min")

    @property
    def end_utc(self):
        return self._bound("max")


@dataclass(frozen=True)
class DataSourceStatus:
    provider: str
    status: str
    interval: str
    rows: int = 0
    latest_timestamp_utc: datetime | None = None
    stale: bool = False
    error: str | None = None
    first_available_utc: datetime | None = None
    latest_available_utc: datetime | None = None
    expected_latest_utc: datetime | None = None
    missing_internal_timestamps: tuple = ()
    contiguous_count: int = 0

    def __post_init__(self):
        status = str(self.status).strip().upper()
        if status not in STATUS_VALUES:
            raise ValueError(f"Unsupported status {self.status!r}")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "provider", _label(self.provider))
        object.__setattr__(self, "interval", normalize_interval(self.interval))
        for name in ("latest_timestamp_utc", "first_available_utc", "latest_available_utc", "expected_latest_utc"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, utc_timestamp(value))
        object.__setattr__(self, "missing_internal_timestamps",
                           tuple(utc_timestamp(value) for value in self.missing_internal_timestamps))


@dataclass(frozen=True)
class ResearchDataset:
    as_of_utc: datetime
    histories: Mapping[str, CandleSeries]
    statuses: Mapping[str, DataSourceStatus] = field(default_factory=dict)
    metadata: Mapping[str, Mapping] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "as_of_utc", utc_timestamp(self.as_of_utc))
        histories = dict(self.histories)
        if not all(isinstance(series, CandleSeries) for series in histories.values()):
            raise TypeError("histories must contain CandleSeries values")
        if not all(isinstance(status, DataSourceStatus) for status in self.statuses.values()):
            raise TypeError("statuses must contain DataSourceStatus values")
        object.__setattr__(self, "histories", MappingProxyType(histories))
        object.__setattr__(self, "statuses", MappingProxyType(dict(self.statuses)))
        object.__setattr__(self, "metadata", _freeze(self.metadata))
