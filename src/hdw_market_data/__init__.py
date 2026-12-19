"""Public shared market-data contracts."""
from .intervals import interval_to_timedelta, normalize_interval
from .models import CandleSeries, DataSourceStatus, ResearchDataset, STATUS_VALUES
from .validation import validate_candle_grid
from .sources import CandleSource, HistoricalDatasetSource

__all__ = ["CandleSeries", "DataSourceStatus", "ResearchDataset", "STATUS_VALUES",
           "interval_to_timedelta", "normalize_interval", "validate_candle_grid",
           "CandleSource", "HistoricalDatasetSource", "BinanceCandleSource", "HdwCryptoDataArchiveAdapter",
           "HdwCoinbaseCandleSource", "HdwCoinbaseArchiveSource", "YahooStockSource"]


def __getattr__(name):
    # Pure domain imports must not load HTTP or archive-package infrastructure.
    if name in {"HdwCoinbaseCandleSource", "HdwCoinbaseArchiveSource", "YahooStockSource"}:
        from . import backends
        return getattr(backends, name)
    if name == "BinanceCandleSource":
        from .live import BinanceCandleSource
        return BinanceCandleSource
    if name == "HdwCryptoDataArchiveAdapter":
        from .historical import HdwCryptoDataArchiveAdapter
        return HdwCryptoDataArchiveAdapter
    raise AttributeError(name)

__version__ = '0.2.0'
