"""Focused P3 checks: actual installed backend code with synthetic transport/data."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from hdw_market_data import (HdwCoinbaseCandleSource, HdwCoinbaseArchiveSource,
                             YahooStockSource, BinanceCandleSource, HdwCryptoDataArchiveAdapter)
from hdw_market_data.assets import AssetSpec
from hdw_market_data.binance_client import BinanceClient
from hdw_market_data.market_data_service import MarketDataService
from hdw_market_data.sources import research_dataset


START = pd.Timestamp('2026-01-01T00:00Z')
COIN = AssetSpec('COINBASE:SPOT:ALPHA:USD', 'coinbase', 'ALPHA-USD',
                 metadata={'asset_class': 'crypto', 'quote_currency': 'USD'})
STOCK = AssetSpec('YAHOO:EXCHANGE:EQUITY:USD', 'yahoo', 'EQUITY',
                  metadata={'asset_class': 'equity'})
REGISTRY = {spec.symbol: spec for spec in (COIN, STOCK)}


def response(payload, status=200):
    result = requests.Response()
    result.status_code, result._content = status, json.dumps(payload).encode()
    result._content_consumed = True
    result.close = Mock()
    return result


def coin_source(payloads):
    backend = pytest.importorskip('hdw_crypto_data')
    session = SimpleNamespace(get=Mock(side_effect=payloads))
    client = backend.CoinbaseClient(session=session, max_attempts=1,
                                    min_request_interval=0, backoff_factor=0)
    return HdwCoinbaseCandleSource(asset_registry=REGISTRY, client=client), session


def stock_payload():
    first = pd.Timestamp(datetime.now(timezone.utc)).normalize()-pd.Timedelta(days=1)+pd.Timedelta(hours=14, minutes=30)
    second = first+pd.Timedelta(hours=1)
    return {'meta': {'currency': 'USD', 'exchangeName': 'SYNTHETIC', 'fullExchangeName': 'Synthetic Exchange'},
            'timestamp': [int(second.timestamp()), int(first.timestamp()), int(second.timestamp())],
            'indicators': {'quote': [{'open': [10., 10., 10.], 'high': [12., 12., 12.],
                'low': [9., 9., 9.], 'close': [11., 11., 11.5], 'volume': [100., None, 200.]}]}}


def stock_source(payload):
    backend = pytest.importorskip('hdw_stock_data')
    from hdw_stock_data.yahoo_client import YahooClient
    session = SimpleNamespace(get=Mock(return_value=response({'chart': {'result': [payload], 'error': None}})), headers={})
    loader = backend.YahooStockLoader(YahooClient(session=session, max_retries=1))
    return YahooStockSource(asset_registry=REGISTRY, loader=loader), session


@pytest.mark.parametrize('interval', ['15m', '1h'])
def test_coinbase_microseconds_ranges_empty_windows_duplicates_and_transport(interval):
    step = pd.Timedelta(minutes=15 if interval == '15m' else 60)
    end = START+301*step
    last = end-step
    row = [int(last.timestamp()), 9., 12., 10., 11., 100.]
    source, session = coin_source([response([]), response([row, row])])
    series = source.load(COIN.symbol, interval=interval, start_utc=START,
                          end_utc=end+pd.Timedelta(seconds=1), as_of_utc=end+step)
    assert list(series.frame.index) == [last]
    assert series.frame.attrs['data_status'].status == 'SHORT_HISTORY'
    assert series.frame.attrs['data_status'].expected_latest_utc == last
    assert series.as_of_utc == end+step
    dataset = research_dataset({COIN.symbol: series}, as_of_utc=end+step)
    metadata = dataset.metadata[COIN.symbol]
    assert metadata['provider'] == 'coinbase' and metadata['quote_currency'] == 'USD'
    assert metadata['backend_timestamp_unit'] == 'us' and metadata['historical_availability'] is None
    assert metadata['source_provenance']['windows'][0]['rows'] == 0
    assert metadata['source_provenance']['windows'][1]['rows'] == 1
    assert 'coalesces' in metadata['normalization_warnings'][0]
    assert session.get.call_count == 2
    assert session.get.call_args_list[0].kwargs['params']['start'] == START.isoformat()
    assert session.get.call_args_list[0].kwargs['params']['granularity'] == int(step.total_seconds())


@pytest.mark.parametrize('payload,status,expected', [([], 200, 'MISSING'),
    ([[1, 2]], 200, 'INVALID_DATA'), ([], 503, 'ERROR')])
def test_coinbase_empty_strict_rejection_and_provider_failures(payload, status, expected):
    source, _ = coin_source([response(payload, status)])
    series = source.load(COIN.symbol, interval='1h', start_utc=START, as_of_utc=START+pd.Timedelta(hours=1))
    assert series.rows == 0 and series.frame.attrs['data_status'].status == expected


def test_unsupported_coinbase_daily_and_equity_historical_requests_are_explicit():
    with pytest.raises(ValueError, match='not 1d'):
        HdwCoinbaseCandleSource(asset_registry=REGISTRY).load(COIN.symbol, interval='1d',
            start_utc=START, as_of_utc=START+pd.Timedelta(days=2))
    source = YahooStockSource(asset_registry=REGISTRY)
    with pytest.raises(ValueError, match='historical'):
        source.load(STOCK.symbol, as_of_utc=START)
    with pytest.raises(ValueError, match='historical'):
        source.load(STOCK.symbol, start_utc=START)
    with pytest.raises(ValueError, match='1h'):
        source.load(STOCK.symbol, interval='1d')
    with pytest.raises(ValueError, match='730'):
        source.load(STOCK.symbol, days=731)


def test_stock_descriptor_warnings_nullable_volume_and_half_hours():
    source, session = stock_source(stock_payload())
    series = source.load(STOCK.symbol, days=7)
    frame = series.frame
    assert len(frame) == 2 and list(frame.index.minute) == [30, 30]
    assert pd.isna(frame.volume.iloc[0]) and str(frame.number_of_trades.dtype) == 'Float64'
    assert frame.number_of_trades.isna().all() and 'data_status' not in frame.attrs
    clock = pd.Timestamp(datetime.now(timezone.utc))
    dataset = research_dataset({STOCK.symbol: series}, as_of_utc=clock)
    metadata = dataset.metadata[STOCK.symbol]
    assert not dataset.statuses and metadata['temporal_quality_available'] is False
    assert metadata['completion_guarantee'] is None and metadata['acquisition_cutoff_utc'] is None
    assert metadata['adjusted'] is False and metadata['trading_currency'] == 'USD'
    assert metadata['exchange'] == 'Synthetic Exchange' and metadata['rows'] == 2
    assert metadata['source_provenance']['descriptor']['actual_start'] == frame.index[0]
    assert metadata['normalization_warnings']
    assert session.get.call_args.kwargs['params']['interval'] == '1h'
    with pytest.raises(ValueError, match='continuous crypto'):
        MarketDataService(asset_registry=REGISTRY, providers={}).build_snapshot(
            assets=[STOCK.symbol], history_days=3, as_of=clock)


def test_stock_uses_existing_supplied_schedule_without_finality_claim():
    payload = stock_payload()
    opens = pd.DatetimeIndex(pd.to_datetime(sorted(set(payload['timestamp'])), unit='s', utc=True))
    schedule = {'calendar': 'synthetic', 'source': 'synthetic unit schedule, not an actual exchange calendar',
        'interval': '1h', 'coverage_start_utc': opens[0],
        'coverage_end_utc': pd.Timestamp(datetime.now(timezone.utc))+pd.Timedelta(days=1),
        'bars': pd.DataFrame({'close_utc': opens+pd.Timedelta(hours=1)}, index=opens)}
    source, _ = stock_source(payload)
    series = source.load(STOCK.symbol, days=7, expected_schedule=schedule)
    dataset = research_dataset({STOCK.symbol: series}, as_of_utc=datetime.now(timezone.utc))
    assert dataset.statuses[STOCK.symbol].status == 'OK'
    assert dataset.metadata[STOCK.symbol]['scheduled_close_assessment'] is True
    assert dataset.metadata[STOCK.symbol]['provider_final'] is None
    assert dataset.metadata[STOCK.symbol]['completion_guarantee'] is None


@pytest.mark.parametrize('payload,expected', [({'timestamp': []}, 'MISSING'),
                                            ({'timestamp': [1]}, 'INVALID_DATA')])
def test_stock_backend_empty_and_invalid_responses_are_explicit(payload, expected):
    source, _ = stock_source(payload)
    series = source.load(STOCK.symbol, days=7)
    assert series.frame.attrs['data_status'].status == expected


def test_stock_transport_failure_uses_backend_error_contract():
    source, session = stock_source(stock_payload())
    session.get.side_effect = requests.Timeout('synthetic timeout')
    series = source.load(STOCK.symbol, days=7)
    assert series.frame.attrs['data_status'].status == 'ERROR'
    assert series.rows == 0


def test_mixed_research_retains_distinct_source_clocks_and_guarantees():
    row = [int(START.timestamp()), 9., 12., 10., 11., 100.]
    crypto, _ = coin_source([response([row])])
    stock, _ = stock_source(stock_payload())
    one = crypto.load(COIN.symbol, interval='1h', start_utc=START, as_of_utc=START+pd.Timedelta(hours=1))
    two = stock.load(STOCK.symbol, days=7)
    dataset = research_dataset({COIN.symbol: one, STOCK.symbol: two}, as_of_utc=datetime.now(timezone.utc))
    assert set(dataset.histories) == {COIN.symbol, STOCK.symbol}
    assert dataset.statuses[COIN.symbol].status == 'OK' and STOCK.symbol not in dataset.statuses
    assert dataset.metadata[COIN.symbol]['acquisition_cutoff_utc'] == one.as_of_utc
    assert dataset.metadata[STOCK.symbol]['acquisition_cutoff_utc'] is None


def test_actual_coinbase_archive_provision_build_and_strict_load(tmp_path):
    backend = pytest.importorskip('hdw_crypto_data')
    cutoff = START+pd.Timedelta(hours=26)

    def candles(product, *, interval, start, end, as_of):
        index = pd.date_range(start, end, freq='h', inclusive='left')
        return pd.DataFrame({'open_time': [stamp.value//1000 for stamp in index],
            'open': 10., 'high': 12., 'low': 9., 'close': 11., 'volume': 100.})

    client = SimpleNamespace(get_candles=candles)
    backend.CoinbaseArchiveProvisioner(tmp_path, client=client).provision(COIN.market,
        interval='1h', start=START, end=START+pd.Timedelta(days=1), as_of=cutoff)
    result = backend.TotalDatasetBuilder(COIN.market, {'datastore_root': str(tmp_path)},
        provider='coinbase', interval='1h', as_of=cutoff, recent_source=client,
        current_dir=str(tmp_path/'totals')).build()
    assert result.rows == 26
    series = HdwCoinbaseArchiveSource({}, total_dir=tmp_path/'totals', asset_registry=REGISTRY,
        required_periods=26).load(COIN.symbol, interval='1h', start_utc=START, as_of_utc=cutoff)
    assert series.rows == 26 and series.frame.attrs['data_status'].status == 'OK'
    metadata = research_dataset({COIN.symbol: series}, as_of_utc=cutoff).metadata[COIN.symbol]
    assert metadata['source_provenance']['dataset_metadata']['provider'] == 'coinbase'


def test_existing_binance_archive_with_actual_backend_and_synthetic_csv(tmp_path):
    pytest.importorskip('hdw_crypto_data')
    from hdw_crypto_data.total_dataset_loader import DEFAULT_COLUMNS
    spec = AssetSpec('BINANCE:SPOT:BTC:USDT', 'binance', 'BTCUSDT',
                     metadata={'asset_class': 'crypto', 'quote_currency': 'USDT'})
    rows = [[int(stamp.timestamp()*1000), 10., 12., 9., 11., 100.,
             int((stamp+pd.Timedelta(hours=1)).timestamp()*1000)-1, 0., 0, 0., 0., 0.]
            for stamp in pd.date_range(START, periods=3, freq='h')]
    pd.DataFrame(rows, columns=DEFAULT_COLUMNS).to_csv(tmp_path/'BTCUSDT-total.csv', index=False)
    result = HdwCryptoDataArchiveAdapter({}, total_dir=tmp_path,
        asset_registry={spec.symbol: spec}).load(spec.symbol, interval='1h', start_utc=START,
                                               as_of_utc=START+pd.Timedelta(hours=3))
    assert result.rows == 3 and result.frame.attrs['data_status'].status == 'OK'


def test_native_binance_keeps_forward_pagination_endpoint_and_cutoff():
    spec = AssetSpec('BINANCE:SPOT:BTC:USDT', 'binance', 'BTCUSDT')
    index = pd.date_range(START, periods=1001, freq='h')
    rows = [[int(stamp.timestamp()*1000), 10., 12., 9., 11., 100.,
             int((stamp+pd.Timedelta(hours=1)).timestamp()*1000)-1, 0., 0, 0., 0., 0.] for stamp in index]
    client = BinanceClient(retries=1)
    client.session.close()
    session = SimpleNamespace(get=Mock(side_effect=[response(rows[:1000]), response(rows[1000:])]))
    client.session, client.BINANCE_BASE = session, 'https://synthetic.invalid'
    result = BinanceCandleSource(client=client, asset_registry={spec.symbol: spec}).load(
        spec.symbol, interval='1h', start_utc=START, as_of_utc=index[-1]+pd.Timedelta(hours=1))
    assert result.rows == 1001 and result.frame.attrs['data_status'].status == 'OK'
    assert session.get.call_count == 2
    assert session.get.call_args_list[1].kwargs['params']['startTime'] == rows[1000][0]
    assert session.get.call_args_list[0].args[0] == 'https://synthetic.invalid/api/v3/klines'


def test_optional_backend_errors_are_actionable_and_imports_stay_lazy(monkeypatch):
    import hdw_market_data.backends as adapters

    def unavailable(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(adapters, 'import_module', unavailable)
    with pytest.raises(ImportError, match=r'\[crypto\]'):
        HdwCoinbaseCandleSource(asset_registry=REGISTRY).load(COIN.symbol, interval='1h',
            start_utc=START, as_of_utc=START+pd.Timedelta(hours=1))
    with pytest.raises(ImportError, match=r'\[stocks\]'):
        YahooStockSource(asset_registry=REGISTRY).load(STOCK.symbol, days=7)
