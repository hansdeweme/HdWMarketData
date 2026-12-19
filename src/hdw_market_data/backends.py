"""Explicit optional acquisition adapters; native paths remain independent."""
from dataclasses import asdict
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path

import pandas as pd

from .intervals import interval_to_timedelta, normalize_interval
from .models import CandleSeries, utc_timestamp
from .sources import failed_series, observed_series
from .validation import validate_candle_grid


def _backend(module, extra):
    try:
        return import_module(module)
    except ImportError as exc:
        raise ImportError(f'Install hdw-market-data[{extra}] to use this acquisition backend') from exc


def _instrument(registry, asset, provider, asset_class):
    spec = registry[str(asset).strip().upper()]
    if spec.provider != provider or spec.metadata.get('asset_class') not in (None, asset_class):
        raise ValueError(f'This source requires a {provider} {asset_class} instrument')
    return spec


def _with_metadata(series, metadata):
    frame = series.frame
    frame.attrs['market_metadata'] = metadata
    return CandleSeries(series.asset, series.market, series.provider, series.interval, frame, series.as_of_utc)


class HdwCoinbaseCandleSource:
    """Coinbase 15m/1h whole-candle windows through hdw_crypto_data>=0.7.0."""
    def __init__(self, *, asset_registry, client=None, **client_options):
        self.asset_registry = dict(asset_registry)
        self.client, self.client_options = client, client_options

    def load(self, asset, *, interval, start_utc, as_of_utc, end_utc=None):
        interval = normalize_interval(interval)
        if interval not in ('15m', '1h'):
            raise ValueError('Delegated Coinbase 0.7.0 supports 15m and 1h, not 1d')
        start, cutoff = utc_timestamp(start_utc), utc_timestamp(as_of_utc)
        end = utc_timestamp(end_utc) if end_utc is not None else cutoff
        step = interval_to_timedelta(interval)
        stop = min(end, cutoff).floor(step)
        if start >= end or start.ceil(step) >= stop:
            raise ValueError('Requested range must contain a whole completed candle')
        spec = _instrument(self.asset_registry, asset, 'coinbase', 'crypto')
        backend = _backend('hdw_crypto_data', 'crypto')
        identity = backend.resolve_market(spec.market, provider='coinbase', interval=interval)
        if spec.metadata.get('quote_currency') not in (None, identity.quote):
            raise ValueError('Registered quote currency contradicts the Coinbase product')
        metadata = {**spec.metadata, 'instrument_id': spec.symbol, 'provider': 'coinbase',
            'market': spec.market, 'asset_class': 'crypto', 'backend': 'hdw_crypto_data',
            'backend_version': backend.__version__, 'base_asset': identity.base,
            'quote_currency': identity.quote, 'volume_denomination': 'base_asset',
            'interval': interval, 'timestamp_meaning': 'bar_open', 'backend_timestamp_unit': 'us',
            'requested_start_utc': start, 'requested_end_utc': end,
            'acquisition_cutoff_utc': cutoff, 'validation_cutoff_utc': stop,
            'completion_guarantee': 'whole_bars_completed_by_requested_cutoff',
            'temporal_quality_available': True,
            'historical_availability': None, 'provider_final': None,
            'normalization_warnings': ('Backend sorts and coalesces identical duplicates; rejects conflicting or malformed payloads. Original response defects are not preserved.',),
            'source_provenance': {'operation': 'CoinbaseClient.iter_windows', 'windows': []},
            'acquisition_started_at_utc': datetime.now(timezone.utc)}
        owned = self.client is None
        client = self.client if self.client is not None else backend.CoinbaseClient(**self.client_options)
        try:
            frames = []
            for window in client.iter_windows(spec.market, interval=interval, start=start, end=end, as_of=cutoff):
                metadata['source_provenance']['windows'].append(
                    {'start_utc': window.start, 'end_utc': window.end, 'rows': len(window.frame)})
                frames.append(window.frame)
            raw = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
                columns=['open_time', 'open', 'high', 'low', 'close', 'volume'])
            frame = raw[['open', 'high', 'low', 'close', 'volume']].copy()
            frame.index = pd.DatetimeIndex(pd.to_datetime(raw.open_time, unit='us', utc=True), name='dt')
            quality = validate_candle_grid(frame, interval=interval, as_of=stop,
                required_periods=int((stop-start.ceil(step))/step), provider='coinbase')
            series = observed_series(spec.symbol, spec.market, 'coinbase', interval, frame,
                                     as_of_utc=cutoff, status=quality)
        except backend.CoinbaseResponseError as exc:
            series = failed_series(spec.symbol, spec.market, 'coinbase', interval, cutoff, exc, status='INVALID_DATA')
        except Exception as exc:
            series = failed_series(spec.symbol, spec.market, 'coinbase', interval, cutoff, exc)
        finally:
            if owned:
                client.close()
        metadata['retrieved_at_utc'] = datetime.now(timezone.utc)
        return _with_metadata(series, metadata)


class HdwCoinbaseArchiveSource:
    """Read verified Coinbase totals via the backend's strict research loader."""
    def __init__(self, settings, *, total_dir, asset_registry, required_periods=None):
        self.settings, self.total_dir = dict(settings), str(Path(total_dir).resolve())
        self.asset_registry, self.required_periods = dict(asset_registry), required_periods

    def load(self, asset, *, interval, start_utc=None, end_utc=None, as_of_utc=None, update=False):
        if update:
            raise ValueError('Provision/build Coinbase totals explicitly through hdw_crypto_data; this adapter is read-only')
        interval = normalize_interval(interval)
        if interval not in ('15m', '1h'):
            raise ValueError('Coinbase archives in backend 0.7.0 support 15m and 1h')
        cutoff = utc_timestamp(as_of_utc)
        start = utc_timestamp(start_utc) if start_utc is not None else None
        end = utc_timestamp(end_utc) if end_utc is not None else cutoff
        step = interval_to_timedelta(interval)
        stop = min(end, cutoff).floor(step)
        if start is not None and start >= stop:
            raise ValueError('start_utc must precede the completed range endpoint')
        spec = _instrument(self.asset_registry, asset, 'coinbase', 'crypto')
        backend = _backend('hdw_crypto_data', 'crypto')
        identity = backend.resolve_market(spec.market, provider='coinbase', interval=interval)
        if spec.metadata.get('quote_currency') not in (None, identity.quote):
            raise ValueError('Registered quote currency contradicts the Coinbase product')
        metadata = {**spec.metadata, 'instrument_id': spec.symbol, 'provider': 'coinbase',
            'market': spec.market, 'asset_class': 'crypto', 'backend': 'hdw_crypto_data',
            'backend_version': backend.__version__, 'quote_currency': identity.quote,
            'base_asset': identity.base, 'volume_denomination': 'base_asset',
            'interval': interval, 'timestamp_meaning': 'bar_open',
            'requested_start_utc': start, 'requested_end_utc': end,
            'acquisition_started_at_utc': datetime.now(timezone.utc),
            'acquisition_cutoff_utc': cutoff, 'validation_cutoff_utc': stop,
            'completion_guarantee': 'whole_bars_completed_by_requested_cutoff',
            'temporal_quality_available': True,
            'historical_availability': None, 'provider_final': None}
        try:
            loader = backend.TotalDatasetLoader(spec.market, self.settings, provider='coinbase',
                                                 interval=interval, current_dir=self.total_dir)
            path = loader.find_total_dataset_file(interval=interval)
            raw = loader.load_research_dataframe(file_path=path, interval=interval, preferred_tz='UTC')
            metadata['source_provenance'] = {'path': path, 'dataset_metadata': raw.attrs.get('dataset_metadata')}
            metadata['normalization_warnings'] = ('Backend verifies archive identity, checksums, OHLCV and uniqueness before adaptation; malformed original input is rejected, not preserved.',)
            mask = raw.index+step <= stop
            if start is not None:
                mask &= raw.index >= start
            frame = raw.loc[mask, ['open', 'high', 'low', 'close', 'volume']]
            quality = validate_candle_grid(frame, interval=interval, as_of=stop,
                required_periods=self.required_periods, provider='coinbase')
            series = observed_series(spec.symbol, spec.market, 'coinbase', interval, frame,
                                     as_of_utc=cutoff, status=quality)
        except FileNotFoundError as exc:
            series = failed_series(spec.symbol, spec.market, 'coinbase', interval, cutoff, exc, status='MISSING')
        except ValueError as exc:
            series = failed_series(spec.symbol, spec.market, 'coinbase', interval, cutoff, exc, status='INVALID_DATA')
        except Exception as exc:
            series = failed_series(spec.symbol, spec.market, 'coinbase', interval, cutoff, exc)
        metadata['retrieved_at_utc'] = datetime.now(timezone.utc)
        return _with_metadata(series, metadata)


class YahooStockSource:
    """Rolling hourly equity observations; no historical cutoff capability."""
    def __init__(self, *, asset_registry, loader=None):
        self.asset_registry, self.loader = dict(asset_registry), loader

    def load(self, asset, *, interval='1h', days=730, start_utc=None, end_utc=None,
             as_of_utc=None, expected_schedule=None, include_prepost=False):
        if any(value is not None for value in (start_utc, end_utc, as_of_utc)):
            raise ValueError('YahooStockLoader supports rolling live lookback only; historical start/end/as_of requests are unsupported')
        if interval != '1h' or isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 730:
            raise ValueError('Stock backend 0.1.0 supports 1h with an integer lookback of 1–730 days')
        spec = _instrument(self.asset_registry, asset, 'yahoo', 'equity')
        backend = _backend('hdw_stock_data', 'stocks')
        loader = self.loader if self.loader is not None else backend.YahooStockLoader()
        started = datetime.now(timezone.utc)
        metadata = {**spec.metadata, 'instrument_id': spec.symbol, 'asset_class': 'equity',
            'provider': 'yahoo', 'market': spec.market, 'backend': 'hdw_stock_data',
            'backend_version': backend.__version__, 'interval': interval,
            'requested_lookback_days': days, 'acquisition_started_at_utc': started,
            'acquisition_cutoff_utc': None, 'historical_availability': None,
            'provider_final': None, 'completion_guarantee': None,
            'temporal_quality_available': False,
            'session_scope': 'regular_and_extended' if include_prepost else 'regular',
            'timestamp_meaning': 'bar_open',
            'volume_denomination': spec.metadata.get('volume_denomination')}
        try:
            result = loader.load(spec.market, interval=interval, days=days,
                                 preferred_tz='UTC', include_prepost=include_prepost)
        except backend.EmptyDatasetError as exc:
            clock = datetime.now(timezone.utc)
            metadata['retrieved_at_utc'] = clock
            return _with_metadata(failed_series(spec.symbol, spec.market, 'yahoo', interval, clock,
                                                exc, status='MISSING'), metadata)
        except (backend.DatasetNormalizationError, backend.DatasetValidationError, backend.YahooResponseError) as exc:
            clock = datetime.now(timezone.utc)
            metadata['retrieved_at_utc'] = clock
            return _with_metadata(failed_series(spec.symbol, spec.market, 'yahoo', interval, clock,
                                                exc, status='INVALID_DATA'), metadata)
        except Exception as exc:
            clock = datetime.now(timezone.utc)
            metadata['retrieved_at_utc'] = clock
            return _with_metadata(failed_series(spec.symbol, spec.market, 'yahoo', interval, clock, exc), metadata)
        clock = datetime.now(timezone.utc)
        descriptor = asdict(result.descriptor)
        metadata.update(retrieved_at_utc=clock, exchange=result.descriptor.exchange,
            trading_currency=result.descriptor.currency, dataframe_timezone=result.descriptor.timezone,
            adjusted=result.descriptor.adjusted, actual_start=result.descriptor.actual_start,
            actual_end=result.descriptor.actual_end, rows=result.descriptor.rows,
            normalization_warnings=result.warnings,
            source_provenance={'operation': 'YahooStockLoader.load', 'descriptor': descriptor})
        frame = result.dataframe.copy(deep=True)
        frame.attrs.pop('data_status', None)
        if expected_schedule is not None:
            frame.attrs['data_status'] = validate_candle_grid(frame, interval=interval, as_of=clock,
                provider='yahoo', market_metadata=metadata, expected_schedule=expected_schedule)
            metadata.update(temporal_quality_available=True, calendar=expected_schedule['calendar'],
                scheduled_close_assessment=True, schedule_source=expected_schedule['source'],
                schedule_coverage_start_utc=expected_schedule['coverage_start_utc'],
                schedule_coverage_end_utc=expected_schedule['coverage_end_utc'])
        return _with_metadata(CandleSeries(spec.symbol, spec.market, 'yahoo', interval, frame, clock), metadata)
