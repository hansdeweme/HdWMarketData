"""Immutable market observations; pandas histories are returned as copies."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from types import MappingProxyType

import pandas as pd
import numpy as np

from .market_dates import utc_as_of, completed_date


DAILY_COLUMNS = ["open", "high", "low", "close", "volume"]


def validate_daily_grid(frame, *, as_of, required_days=None, market_metadata=None):
    """Describe available UTC coverage without filling or compressing missing days."""
    if (market_metadata or {}).get('asset_class') not in (None, 'crypto'):
        raise ValueError('Daily grid validation requires continuous crypto days')
    end = completed_date(as_of)
    index = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
    dates = index.dropna().normalize().unique().sort_values()
    missing = (pd.date_range(dates[0], dates[-1], freq="D").difference(dates)
               if len(dates) else pd.DatetimeIndex([], tz="UTC"))
    contiguous = 0
    for day in reversed(dates):
        if day != end - pd.Timedelta(days=contiguous):
            break
        contiguous += 1
    invalid = (frame.attrs.get('invalid_daily_input', False) or index.hasnans or index.has_duplicates or not index.equals(index.normalize())
               or bool((index > end).any()))
    prices = frame.reindex(columns=DAILY_COLUMNS[:4]).apply(pd.to_numeric, errors="coerce")
    if len(frame):
        invalid = invalid or not (np.isfinite(prices.to_numpy()).all() and (prices > 0).all().all())
        invalid = invalid or bool(((prices.high < prices[['open', 'close', 'low']].max(axis=1)) |
                                  (prices.low > prices[['open', 'close', 'high']].min(axis=1))).any())
    stale = bool(len(dates) and dates[-1] < end)
    status = ('MISSING' if not len(frame) else 'INVALID_DATA' if invalid else
              'GAPPED' if len(missing) else 'STALE' if stale else
              'SHORT_HISTORY' if required_days and contiguous < required_days else 'OK')
    return dict(status=status, first_available_date=dates[0].date().isoformat() if len(dates) else None,
                latest_available_date=dates[-1].date().isoformat() if len(dates) else None,
                expected_latest_date=end.date().isoformat(),
                missing_internal_dates=tuple(day.date().isoformat() for day in missing),
                contiguous_day_count=contiguous, row_count=len(frame))


def normalize_history(frame, *, as_of, days, market_metadata=None):
    if (market_metadata or {}).get('asset_class') not in (None, 'crypto'):
        raise ValueError('Daily normalization requires continuous crypto days')
    if frame is None or frame.empty:
        return pd.DataFrame(columns=DAILY_COLUMNS, index=pd.DatetimeIndex([], tz="UTC"))
    result = frame.copy()
    result.columns = [str(col).lower() for col in result.columns]
    # Daily adapters guarantee UTC for naive indexes; epochs are parsed by adapters.
    result.index = pd.to_datetime(result.index, utc=True)
    invalid_input = result.index.hasnans or not result.index.equals(result.index.normalize())
    result.index = result.index.normalize()
    duplicates = result.index[result.index.duplicated()].unique()
    for day in duplicates:
        if len(result.loc[[day]].drop_duplicates()) > 1:
            invalid_input = True
    result = result[~result.index.duplicated(keep="last")].sort_index()
    result = result.loc[result.index <= completed_date(as_of)].tail(days)
    result = result.reindex(columns=DAILY_COLUMNS).apply(pd.to_numeric, errors="coerce")
    result.attrs['invalid_daily_input'] = invalid_input or frame.attrs.get('invalid_daily_input', False)
    return result



class HistoryMap(Mapping):
    def __init__(self, histories):
        self.__frames = {coin: frame.copy(deep=True) for coin, frame in histories.items()}

    def __getitem__(self, coin):
        return self.__frames[coin].copy(deep=True)

    def __iter__(self):
        return iter(self.__frames)

    def __len__(self):
        return len(self.__frames)


def freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class DataSourceStatus:
    provider: str
    status: str
    rows: int = 0
    latest_timestamp_utc: datetime | None = None
    stale: bool = False
    error: str | None = None
    first_available_date: str | None = None
    latest_available_date: str | None = None
    expected_latest_date: str | None = None
    missing_internal_dates: tuple = ()
    contiguous_day_count: int = 0


@dataclass(frozen=True)
class MarketSnapshot:
    as_of_utc: datetime
    histories: Mapping
    global_metrics: Mapping = field(default_factory=dict)
    macro_data: Mapping = field(default_factory=dict)
    provider_status: Mapping = field(default_factory=dict)
    asset_metadata: Mapping = field(default_factory=dict)
    observation_date_utc: date = field(init=False)

    def __post_init__(self):
        as_of = utc_as_of(self.as_of_utc)
        object.__setattr__(self, "as_of_utc", as_of)
        object.__setattr__(self, "observation_date_utc", completed_date(as_of).date())
        object.__setattr__(self, "histories", HistoryMap({coin: normalize_history(frame, as_of=as_of, days=max(len(frame), 1),
                market_metadata=self.asset_metadata.get(coin))
                                                     for coin, frame in self.histories.items()}))
        statuses = dict(self.provider_status)
        for coin, frame in self.histories.items():
            if coin not in statuses:
                quality = validate_daily_grid(frame, as_of=as_of)
                status = quality.pop('status')
                quality.pop('row_count')
                latest = frame.index[-1] if len(frame) else None
                statuses[coin] = DataSourceStatus(self.asset_metadata.get(coin, {}).get('provider', 'unknown'),
                    status, len(frame), latest, latest is not None and latest < completed_date(as_of), **quality)
        object.__setattr__(self, 'provider_status', statuses)
        for name in ("global_metrics", "macro_data", "provider_status", "asset_metadata"):
            object.__setattr__(self, name, freeze(getattr(self, name)))

    def history(self, asset):
        return self.histories.get(asset, pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                              index=pd.DatetimeIndex([], tz="UTC")))
