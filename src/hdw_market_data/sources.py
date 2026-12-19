"""Acquisition contracts and status-carrying canonical observations."""
from typing import Protocol

import pandas as pd

from .models import CandleSeries, DataSourceStatus, ResearchDataset, utc_timestamp
from .validation import validate_candle_grid


class CandleSource(Protocol):
    def load(self, asset, *, interval, start_utc, as_of_utc) -> CandleSeries: ...


class HistoricalDatasetSource(Protocol):
    def load(self, asset, *, interval, start_utc=None, end_utc=None,
             as_of_utc=None, update=False) -> CandleSeries: ...


def observed_series(asset, market, provider, interval, frame, *, as_of_utc,
                    required_periods=None, status=None, market_metadata=None,
                    expected_schedule=None):
    frame = frame.copy(deep=True)
    frame.attrs["data_status"] = status or validate_candle_grid(
        frame, interval=interval, as_of=as_of_utc,
        required_periods=required_periods, provider=provider,
        market_metadata=market_metadata, expected_schedule=expected_schedule)
    return CandleSeries(asset, market, provider, interval, frame, as_of_utc)


def failed_series(asset, market, provider, interval, as_of_utc, error, *, status="ERROR"):
    frame = pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                         index=pd.DatetimeIndex([], tz="UTC"))
    return observed_series(asset, market, provider, interval, frame, as_of_utc=as_of_utc,
        status=DataSourceStatus(provider, status, interval, error=str(error)))


def research_dataset(histories, *, as_of_utc):
    """Retain per-source status/metadata in the existing durable envelope.

    Collect after acquisition. A common run clock does not imply simultaneous
    provider publication or change each source's own validation cutoff.
    """
    cutoff = utc_timestamp(as_of_utc)
    statuses, metadata = {}, {}
    for asset, series in histories.items():
        if asset != series.asset or (series.as_of_utc is not None and series.as_of_utc > cutoff):
            raise ValueError('Keys must match instrument identities and the run clock must encompass source clocks')
        frame = series.frame
        if 'data_status' in frame.attrs:
            statuses[asset] = frame.attrs['data_status']
        metadata[asset] = {**frame.attrs.get('market_metadata', {}),
                           'instrument_id': series.asset, 'provider': series.provider,
                           'market': series.market, 'interval': series.interval}
    return ResearchDataset(cutoff, histories, statuses, metadata)
