"""Focused units for P1 registration, routing and market-semantics changes."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from hdw_market_data import CandleSeries, ResearchDataset, validate_candle_grid
from hdw_market_data.assets import AssetSpec, binance_asset
from hdw_market_data.historical import archive_loader
from hdw_market_data.market_data_service import MarketDataService
from hdw_market_data.market_providers import YahooProvider
from hdw_market_data.market_snapshot import MarketSnapshot, normalize_history, validate_daily_grid
from hdw_market_data.sources import observed_series


NOW = pd.Timestamp('2026-12-15T00:00Z')


def frame(index):
    return pd.DataFrame({'open': 10., 'high': 12., 'low': 9., 'close': 11.,
                         'volume': 100.}, index=index)


def test_generic_instrument_registration():
    details = {'asset_class': 'crypto', 'quote_currency': 'EUR', 'venue': 'spot'}
    spec = AssetSpec('binance:spot:btceur', 'Binance', 'BTCEUR', metadata=details)
    registry = {spec.symbol: spec,
                'YAHOO:XNYS:IBM:USD': AssetSpec('YAHOO:XNYS:IBM:USD', 'yahoo', 'IBM',
                                               metadata={'asset_class': 'equity'})}
    details['quote_currency'] = 'USD'
    assert binance_asset('BTCEUR', registry=registry) is spec
    assert binance_asset(spec.symbol, registry=registry) is spec
    assert spec.metadata['quote_currency'] == 'EUR'
    assert not hasattr(spec, 'rotation_candidate')




def test_configurable_routing_and_snapshot_metadata():
    calls = []
    raw = frame(pd.date_range('2026-12-12', periods=3, freq='D', tz='UTC'))
    raw.attrs.update(dataset_metadata={'file_hash': 'fixture-hash'},
                     normalization_warnings=('fixture warning',))

    def load(market, days, *, as_of):
        calls.append((market, days, as_of))
        return raw

    spec = AssetSpec('CUSTOM:SPOT:BTC:EUR', 'custom', 'BTCEUR',
                     metadata={'asset_class': 'crypto', 'quote_currency': 'EUR', 'adjusted': None})
    service = MarketDataService(asset_registry={spec.symbol: spec},
                                providers={'custom': SimpleNamespace(get_daily_history=load)})
    result = service.build_snapshot(assets=[spec.symbol.lower(), spec.symbol], history_days=3, as_of=NOW)
    assert calls == [('BTCEUR', 3, NOW.to_pydatetime())]
    assert result.provider_status[spec.symbol].status == 'OK'
    metadata = result.asset_metadata[spec.symbol]
    assert metadata['quote_currency'] == 'EUR' and metadata['adjusted'] is None
    assert metadata['source_provenance']['file_hash'] == 'fixture-hash'
    assert metadata['normalization_warnings'] == ('fixture warning',)
    assert metadata['acquisition_cutoff_utc'] == NOW.isoformat()
    assert pd.Timestamp(metadata['retrieved_at_utc']).tzinfo is not None
    raw.attrs['dataset_metadata']['file_hash'] = 'changed'
    assert metadata['source_provenance']['file_hash'] == 'fixture-hash'


def test_injected_provider_failure_remains_explicit():
    def load(*args, **kwargs):
        raise RuntimeError('offline provider failure')

    spec = AssetSpec('VENUE:SPOT:BTC:EUR', 'custom', 'BTCEUR')
    service = MarketDataService(asset_registry={spec.symbol: spec},
                                providers={'custom': SimpleNamespace(get_daily_history=load)})
    result = service.build_snapshot(assets=[spec.symbol], history_days=3, as_of=NOW)
    assert result.history(spec.symbol).empty
    assert result.provider_status[spec.symbol].status == 'ERROR'
    assert result.provider_status[spec.symbol].error == 'offline provider failure'


def test_equity_exploration_has_no_fabricated_completion_status():
    observations = frame(pd.to_datetime(['2026-12-11T14:30Z', '2026-12-14T14:30Z']))
    observations['volume'] = float('nan')
    metadata = {'asset_class': 'equity', 'trading_currency': 'USD', 'adjusted': False,
                'temporal_quality_available': False, 'completion_guarantee': None,
                'historical_availability': None, 'normalization_warnings': ('provider warning',)}
    series = CandleSeries('YAHOO:XNYS:IBM:USD', 'IBM', 'yahoo', '1h', observations, NOW)
    dataset = ResearchDataset(NOW, {series.asset: series}, metadata={series.asset: metadata})
    assert not dataset.statuses
    assert dataset.metadata[series.asset]['completion_guarantee'] is None
    pd.testing.assert_frame_equal(dataset.histories[series.asset].frame, observations)
    with pytest.raises(ValueError, match='unavailable'):
        validate_candle_grid(observations, interval='1h', as_of=NOW, market_metadata=metadata)
    with pytest.raises(ValueError, match='unavailable'):
        observed_series(series.asset, 'IBM', 'yahoo', '1h', observations,
                        as_of_utc=NOW, market_metadata=metadata)
    with pytest.raises(ValueError, match='continuous crypto'):
        normalize_history(observations, as_of=NOW, days=3, market_metadata=metadata)
    with pytest.raises(ValueError, match='continuous crypto'):
        validate_daily_grid(observations, as_of=NOW, market_metadata=metadata)
    with pytest.raises(ValueError, match='continuous crypto'):
        MarketSnapshot(NOW, {series.asset: observations}, asset_metadata={series.asset: metadata})
    spec = AssetSpec(series.asset, 'yahoo', 'IBM', metadata=metadata)
    service = MarketDataService(asset_registry={spec.symbol: spec}, providers={})
    with pytest.raises(ValueError, match='continuous crypto'):
        service.build_snapshot(assets=[spec.symbol], history_days=3, as_of=NOW)


def test_equity_schedule_accepts_half_hours_weekends_and_short_final_bars():
    opens = pd.to_datetime(['2026-12-11T14:30Z', '2026-12-11T15:30Z',
                            '2026-12-14T14:30Z', '2026-12-14T15:30Z'])
    closes = pd.to_datetime(['2026-12-11T15:30Z', '2026-12-11T16:00Z',
                             '2026-12-14T15:30Z', '2026-12-14T16:00Z'])
    schedule = {'interval': '1h', 'calendar': 'synthetic-session-calendar',
                'source': 'explicit unit fixture, not an actual exchange schedule',
                'coverage_start_utc': opens[0], 'coverage_end_utc': NOW,
                'bars': pd.DataFrame({'close_utc': closes}, index=opens)}
    observations = frame(opens)
    observations.iloc[0, observations.columns.get_loc('volume')] = float('nan')
    quality = validate_candle_grid(observations, interval='1h', as_of=NOW,
        provider='yahoo', required_periods=4,
        market_metadata={'asset_class': 'equity', 'timestamp_meaning': 'bar_open'},
        expected_schedule=schedule)
    assert quality.status == 'OK'
    assert quality.expected_latest_utc == opens[-1]
    assert quality.contiguous_count == 4
    assert quality.missing_internal_timestamps == ()
    pd.testing.assert_index_equal(observations.index, opens)
    series = observed_series('YAHOO:EXCHANGE:IBM:USD', 'IBM', 'yahoo', '1h', observations,
        as_of_utc=NOW, required_periods=4,
        market_metadata={'asset_class': 'equity', 'timestamp_meaning': 'bar_open'},
        expected_schedule=schedule)
    assert series.frame.attrs['data_status'] == quality


def test_continuous_market_validation_is_unchanged():
    observations = frame(pd.date_range(NOW-pd.Timedelta(hours=3), periods=3, freq='h'))
    default = validate_candle_grid(observations, interval='1h', as_of=NOW, required_periods=3)
    explicit = validate_candle_grid(observations, interval='1h', as_of=NOW,
                                    required_periods=3, market_metadata={'asset_class': 'crypto'})
    assert default == explicit
    assert default.status == 'OK' and default.contiguous_count == 3


def test_archive_uses_registered_quote_currency(monkeypatch):
    calls = []
    spec = AssetSpec('BINANCE:SPOT:BTC:EUR', 'binance', 'BTCEUR',
                     metadata={'asset_class': 'crypto', 'quote_currency': 'EUR'})
    monkeypatch.setitem(sys.modules, 'hdw_crypto_data', SimpleNamespace(
        TotalDatasetLoader=lambda *args, **kwargs: calls.append((args, kwargs))))
    archive_loader(spec.symbol, total_dir=Path.cwd(), asset_registry={spec.symbol: spec})
    assert calls[0][0][0] == 'BTCEUR'
    assert calls[0][0][1]['quote_currency'] == 'EUR'


def test_context_selection_is_injected():
    instruments = {'first': 'SYNTHETIC-A', 'second': 'SYNTHETIC-B'}
    calls = []
    client = SimpleNamespace(get_yahoo_hourly_data=lambda ticker, **kwargs: calls.append(ticker))
    assert YahooProvider(client, instruments={}).get_macro_data(as_of=NOW) == {}
    YahooProvider(client, instruments=instruments).get_macro_data(as_of=NOW)
    assert calls == ['SYNTHETIC-A', 'SYNTHETIC-B']
