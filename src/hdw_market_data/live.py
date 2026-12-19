"""Completed Binance candles using the existing shared retry/pagination client."""
import pandas as pd

from .assets import binance_asset
from .binance_client import BinanceClient
from .intervals import interval_to_timedelta, normalize_interval
from .models import utc_timestamp
from .sources import failed_series, observed_series


class BinanceCandleSource:
    def __init__(self, client=None, *, asset_registry=None, **client_options):
        self.client = client or BinanceClient(**client_options)
        self.asset_registry = asset_registry

    def load(self, asset, *, interval, start_utc, as_of_utc):
        interval = normalize_interval(interval)
        start, as_of = utc_timestamp(start_utc), utc_timestamp(as_of_utc)
        if start >= as_of:
            raise ValueError("start_utc must precede as_of_utc")
        step = interval_to_timedelta(interval)
        cutoff = as_of.floor(step) - step
        market = str(asset).upper()
        try:
            spec = binance_asset(asset, registry=self.asset_registry)
            asset, market = spec.symbol, spec.market
            rows = self.client._fetch_klines_all(market, interval,
                int(start.timestamp() * 1000), int((cutoff + step).timestamp() * 1000) - 1, strict=True)
            if not isinstance(rows, list):
                raise ValueError("Binance returned a non-list candle payload")
            frame = pd.DataFrame(rows, columns=["open_time", "open", "high", "low", "close", "volume",
                "close_time", "quote_volume", "trades", "taker_base", "taker_quote", "ignore"])
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.pop("open_time"), unit="ms", utc=True, errors="coerce"))
            frame = frame[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
            # Binance endTime is inclusive. Defensively enforce the requested
            # open-time window without repairing observations within it.
            frame = frame.loc[frame.index.isna() | ((frame.index >= start) & (frame.index <= cutoff))]
            periods = max(1, int((as_of.floor(step) - start.ceil(step)) / step))
            return observed_series(asset, market, "binance", interval, frame,
                as_of_utc=as_of, required_periods=periods)
        except Exception as exc:
            return failed_series(asset, market, "binance", interval, as_of, exc)
