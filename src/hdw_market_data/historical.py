"""Strict archive observations via the public external HdWCryptoData API."""
from pathlib import Path
from datetime import timedelta
import pandas as pd

from .assets import binance_asset
from .intervals import normalize_interval
from .models import utc_timestamp, DataSourceStatus
from .sources import failed_series, observed_series


def archive_loader(asset, *, settings=None, total_dir, interval='1h', asset_registry=None):
    """Construct the external loader at the shared acquisition boundary."""
    from hdw_crypto_data import TotalDatasetLoader
    spec = binance_asset(asset, registry=asset_registry)
    quote = spec.metadata.get('quote_currency') or (settings or {}).get('quote_currency')
    if not quote:
        raise ValueError('Archive loading requires an explicit quote currency')
    settings = {**(settings or {}), 'data_frequency': normalize_interval(interval),
                'quote_currency': quote}
    return TotalDatasetLoader(spec.market, settings, current_dir=str(Path(total_dir).resolve()))


def find_archive_path(asset, *, settings=None, total_dir, interval='1h', asset_registry=None):
    loader = archive_loader(asset, settings=settings, total_dir=total_dir, interval=interval,
                            asset_registry=asset_registry)
    return Path(loader.find_total_dataset_file(interval=interval))


def load_archive_frame(asset, *, settings=None, total_dir, interval='1h', file_path=None, asset_registry=None):
    """Read exact UTC archive observations without analytical transformations."""
    loader = archive_loader(asset, settings=settings, total_dir=total_dir, interval=interval,
                            asset_registry=asset_registry)
    return loader.load_research_dataframe(file_path=str(file_path) if file_path is not None else None,
                                          interval=interval, preferred_tz='UTC')


def prepare_archive_source(asset, *, settings, total_dir, start_utc, as_of_utc, interval='1h', asset_registry=None):
    """Explicit Vision download/cache preparation followed by the archive adapter."""
    from hdw_crypto_data import BinanceVisionDumper
    spec = binance_asset(asset, registry=asset_registry)
    start, cutoff = utc_timestamp(start_utc), utc_timestamp(as_of_utc)
    if start >= cutoff:
        raise ValueError('start_utc must precede as_of_utc')
    interval = normalize_interval(interval)
    destination = Path(total_dir).resolve()
    settings = {**settings, 'full_spot': str(destination / 'spot')}
    destination.mkdir(parents=True, exist_ok=True)
    dumper = BinanceVisionDumper(settings['full_spot'], data_frequency=interval)
    dumper.dump_data(tickers=[spec.market], date_start=start.date(),
                    date_end=cutoff.date()-timedelta(days=1), is_to_update_existing=True)
    return HdwCryptoDataArchiveAdapter(settings, total_dir=destination, asset_registry=asset_registry)


class HdwCryptoDataArchiveAdapter:
    def __init__(self, settings, *, total_dir, required_periods=None, asset_registry=None):
        self.settings = dict(settings)
        self.total_dir = str(Path(total_dir).resolve())
        self.required_periods = required_periods
        self.asset_registry = asset_registry

    def load(self, asset, *, interval, start_utc=None, end_utc=None,
             as_of_utc=None, update=False):
        interval = normalize_interval(interval)
        if as_of_utc is None:
            raise ValueError("An explicit run as_of_utc is required")
        as_of = utc_timestamp(as_of_utc)
        start = utc_timestamp(start_utc) if start_utc is not None else None
        end = utc_timestamp(end_utc) if end_utc is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("start_utc must precede end_utc")
        # An exclusive historical endpoint supplies the recency context. For
        # unaligned endpoints, the final included open is the preceding grid
        # point; still never claim completion beyond the actual run clock.
        from .intervals import interval_to_timedelta
        validation_as_of = min(as_of, end.ceil(interval_to_timedelta(interval))) if end is not None else as_of
        market = str(asset).upper()
        try:
            spec = binance_asset(asset, registry=self.asset_registry)
            asset, market = spec.symbol, spec.market
            from hdw_crypto_data import TotalDatasetBuilder, TotalDatasetLoader
            quote = spec.metadata.get('quote_currency') or self.settings.get('quote_currency')
            if not quote:
                raise ValueError('Archive loading requires an explicit quote currency')
            settings = {**self.settings, "data_frequency": interval, "quote_currency": quote}
            loader = TotalDatasetLoader(market, settings, current_dir=self.total_dir)
            if not hasattr(loader, "load_research_dataframe"):
                raise RuntimeError("Installed hdw_crypto_data lacks the strict research API; install the foundation version")
            path = None
            if update:
                builder = TotalDatasetBuilder(market, settings, interval=interval)
                builder.current_dir = self.total_dir
                path = builder.build(open_candle="exclude").filepath
            frame = loader.load_research_dataframe(file_path=path, interval=interval, preferred_tz="UTC")
            columns = [column for column in ["open", "high", "low", "close", "volume"] if column in frame]
            missing_columns = set(["open", "high", "low", "close", "volume"]) - set(columns)
            if missing_columns:
                return observed_series(asset, market, "hdw_crypto_data", interval, frame[columns],
                    as_of_utc=validation_as_of, status=DataSourceStatus("hdw_crypto_data", "INVALID_DATA",
                        interval, rows=len(frame), error=f"Missing OHLCV columns: {sorted(missing_columns)}"))
            if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
                return observed_series(asset, market, "hdw_crypto_data", interval, frame[columns],
                    as_of_utc=validation_as_of, required_periods=self.required_periods)
            # Keep malformed timestamps for INVALID_DATA classification, rather
            # than hiding them in a range mask. No sorting/deduplication/filling.
            mask = frame.index.isna()
            # The archive builder can append recent wall-clock bars even for a
            # historical run. Select only bars completed at the requested clock.
            # Keep NaT for validation, and retain all defects inside the range.
            in_range = ~mask & (frame.index < as_of.floor(interval_to_timedelta(interval)))
            if start is not None:
                in_range &= frame.index >= start
            if end is not None:
                in_range &= frame.index < end
            frame = frame.loc[mask | in_range, columns]
            return observed_series(asset, market, "hdw_crypto_data", interval, frame,
                as_of_utc=validation_as_of, required_periods=self.required_periods)
        except FileNotFoundError as exc:
            return failed_series(asset, market, "hdw_crypto_data", interval, validation_as_of, exc, status="MISSING")
        except Exception as exc:
            return failed_series(asset, market, "hdw_crypto_data", interval, validation_as_of, exc)
