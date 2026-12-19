"""Offline library acquisition contracts with synthetic caller-owned instruments."""
from types import SimpleNamespace
import sys

import pandas as pd
import pytest

from hdw_market_data import BinanceCandleSource, CandleSeries, validate_candle_grid
from hdw_market_data.assets import AssetSpec
from hdw_market_data.coinbase_client import CoinbaseClient
from hdw_market_data.market_data_service import MarketDataService
from hdw_market_data.market_providers import HistoricalProvider
from hdw_market_data.market_snapshot import normalize_history, validate_daily_grid


NOW = pd.Timestamp('2026-10-24T10:00:00Z')
REGISTRY = {
    'ALPHA': AssetSpec('ALPHA', 'binance', 'ALPHAUSDT',
                       metadata={'asset_class': 'crypto', 'quote_currency': 'USDT'}),
    'BETA': AssetSpec('BETA', 'coinbase', 'BETA-USD',
                      metadata={'asset_class': 'crypto', 'quote_currency': 'USD'}),
}


def candles(index):
    return pd.DataFrame({'open': 10., 'high': 12., 'low': 9.,
                         'close': 11., 'volume': 100.}, index=index)


def test_daily_normalization_cutoff_and_gap():
    frame = candles(pd.to_datetime(['2026-10-24', '2026-10-23', '2026-10-21'], utc=True))
    normalized = normalize_history(frame, as_of=NOW, days=10)
    assert list(normalized.index.day) == [21, 23]
    quality = validate_daily_grid(normalized, as_of=NOW, required_days=3)
    assert quality['status'] == 'GAPPED'
    assert quality['missing_internal_dates'] == ('2026-10-22',)
    assert len(frame) == 3


def test_conflicting_duplicate_remains_invalid_after_normalization():
    frame = candles(pd.to_datetime(['2026-10-23', '2026-10-23'], utc=True))
    frame.iloc[1, frame.columns.get_loc('close')] = 10.5
    normalized = normalize_history(frame, as_of=NOW, days=10)
    assert len(normalized) == 1
    assert validate_daily_grid(normalized, as_of=NOW)['status'] == 'INVALID_DATA'




def test_daily_service_routes_each_asset_once():
    calls = []

    def load(market, days, *, as_of):
        calls.append((market, days, as_of))
        return candles(pd.date_range('2026-10-21', periods=3, freq='D', tz='UTC'))

    provider = SimpleNamespace(get_daily_history=load)
    service = MarketDataService(asset_registry=REGISTRY,
                               binance_provider=provider, coinbase_provider=provider)
    result = service.build_snapshot(assets=['alpha', 'ALPHA', 'BETA'], history_days=3, as_of=NOW)
    assert [call[0] for call in calls] == ['ALPHAUSDT', 'BETA-USD']
    assert all(status.status == 'OK' for status in result.provider_status.values())


def test_provider_failure_is_reported_without_fabricating_history():
    def fail(*args, **kwargs):
        raise RuntimeError('fixture transport failure')

    provider = SimpleNamespace(get_daily_history=fail)
    service = MarketDataService(asset_registry=REGISTRY,
                               binance_provider=provider, coinbase_provider=provider)
    snapshot = service.build_snapshot(assets=['ALPHA'], history_days=3, as_of=NOW)
    assert snapshot.history('ALPHA').empty
    assert snapshot.provider_status['ALPHA'].status == 'ERROR'
    assert 'fixture transport failure' in snapshot.provider_status['ALPHA'].error


def test_macro_service_uses_shared_session_normalization():
    index = pd.date_range('2026-10-23T13:30Z', periods=7, freq='h')
    frame = candles(index)
    yahoo = SimpleNamespace(get_macro_data=lambda **kwargs: {'spx': frame})
    provider = HistoricalProvider({})
    service = MarketDataService(asset_registry=REGISTRY,
        binance_provider=provider, coinbase_provider=provider, yahoo_provider=yahoo)
    snapshot = service.build_snapshot(assets=[], history_days=3, as_of=NOW, include_macro=True)
    assert snapshot.provider_status['spx'].status == 'OK'
    assert snapshot.macro_data['spx_latest_session_date'] == '2026-10-23'


def test_live_source_parses_epochs_and_excludes_open_candle():
    start = NOW - pd.Timedelta(hours=2)

    def fetch(market, interval, start_ms, end_ms, *, strict):
        assert (market, interval, strict) == ('ALPHAUSDT', '1h', True)
        return [[int(stamp.timestamp() * 1000), '10', '12', '9', '11', '100',
                 int((stamp + pd.Timedelta(hours=1)).timestamp() * 1000) - 1,
                 '0', 0, '0', '0', '0']
                for stamp in pd.date_range(start, NOW, freq='h')]

    source = BinanceCandleSource(client=SimpleNamespace(_fetch_klines_all=fetch), asset_registry=REGISTRY)
    result = source.load('ALPHA', interval='1h', start_utc=start, as_of_utc=NOW)
    assert isinstance(result, CandleSeries)
    assert result.rows == 2
    assert result.frame.attrs['data_status'].status == 'OK'
    assert str(result.frame.index.tz) == 'UTC'


@pytest.mark.parametrize('defect', ['duplicate', 'gap'])
def test_intraday_quality_preserves_observation_defects(defect):
    frame = candles(pd.date_range(NOW-pd.Timedelta(hours=3), periods=3, freq='h'))
    frame = pd.concat([frame, frame.iloc[[-1]]]) if defect == 'duplicate' else frame.drop(frame.index[1])
    status = validate_candle_grid(frame, interval='1h', as_of=NOW)
    assert status.status == ('INVALID_DATA' if defect == 'duplicate' else 'GAPPED')
    assert len(frame) == (4 if defect == 'duplicate' else 2)


def test_coinbase_daily_client_has_no_application_dependency(monkeypatch):
    client = CoinbaseClient()
    stamp = int(pd.Timestamp('2026-10-23T00:00Z').timestamp())
    monkeypatch.setattr(client, 'get_coinbase_candles', lambda *args, **kwargs:
                        [[stamp, 9., 12., 10., 11., 100.]])
    frame = client.get_coinbase_daily_history('BETA-USD', 3, as_of=NOW)
    assert list(frame.index.day) == [23]
    assert frame.iloc[0]['close'] == 11.


def test_archive_preparation_and_reads_use_shared_boundary(monkeypatch, tmp_path):
    from hdw_market_data.historical import prepare_archive_source, find_archive_path, load_archive_frame

    calls = {}
    expected = candles(pd.date_range('2026-10-23', periods=3, freq='h', tz='UTC'))

    class Loader:
        def __init__(self, market, settings, *, current_dir):
            assert market == 'ALPHAUSDT'
            assert settings['data_frequency'] == '1h'
            assert settings['quote_currency'] == 'USDT'
            self.folder = current_dir

        def find_total_dataset_file(self, *, interval):
            return str(tmp_path / 'ALPHAUSDT-total.csv')

        def load_research_dataframe(self, **kwargs):
            assert kwargs['preferred_tz'] == 'UTC'
            assert kwargs['interval'] == '1h'
            return expected.copy()

    class Dumper:
        def __init__(self, folder, *, data_frequency):
            calls['folder'] = folder
            assert data_frequency == '1h'

        def dump_data(self, **kwargs):
            calls.update(kwargs)

    monkeypatch.setitem(sys.modules, 'hdw_crypto_data',
                        SimpleNamespace(TotalDatasetLoader=Loader, BinanceVisionDumper=Dumper))
    settings = {'unrelated_setting': 1}
    source = prepare_archive_source('ALPHA', settings=settings, total_dir=tmp_path,
                                    start_utc='2026-10-21T00:00Z', as_of_utc=NOW, asset_registry=REGISTRY)
    assert calls['tickers'] == ['ALPHAUSDT']
    assert calls['date_end'].isoformat() == '2026-10-23'
    assert calls['folder'] == str(tmp_path / 'spot')
    assert settings == {'unrelated_setting': 1}
    assert source.total_dir == str(tmp_path)
    path = find_archive_path('ALPHA', total_dir=tmp_path, asset_registry=REGISTRY)
    pd.testing.assert_frame_equal(load_archive_frame('ALPHA', total_dir=tmp_path, file_path=path, asset_registry=REGISTRY), expected)


