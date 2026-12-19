"""Strict archive adapter: mocked offline by default; optional explicit local read."""
import argparse
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from hdw_market_data.assets import AssetSpec
from hdw_market_data.historical import HdwCryptoDataArchiveAdapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--total-dir', help='Read an existing local archive with the archive extra')
    parser.add_argument('--market', default='BTCUSDT')
    parser.add_argument('--quote', default='USDT')
    arguments = parser.parse_args()
    clock = pd.Timestamp('2026-01-06T00:00Z')
    spec = AssetSpec(f'BINANCE:SPOT:{arguments.market}', 'binance', arguments.market,
                     metadata={'asset_class': 'crypto', 'quote_currency': arguments.quote})
    registry = {spec.symbol: spec}
    if arguments.total_dir:
        result = HdwCryptoDataArchiveAdapter({}, total_dir=arguments.total_dir,
            asset_registry=registry).load(spec.symbol, interval='1h',
                                          as_of_utc=clock, update=False)
        print(result.frame.attrs['data_status'].status)
        return

    synthetic = pd.DataFrame({'open': 10., 'high': 12., 'low': 9., 'close': 11., 'volume': 100.},
        index=pd.date_range(clock-pd.Timedelta(hours=3), periods=3, freq='h'))
    loader = SimpleNamespace(load_research_dataframe=lambda **kwargs: synthetic.copy())
    backend = SimpleNamespace(TotalDatasetLoader=lambda *args, **kwargs: loader,
                              TotalDatasetBuilder=None)
    with patch.dict(sys.modules, {'hdw_crypto_data': backend}):
        result = HdwCryptoDataArchiveAdapter({}, total_dir='.', asset_registry=registry,
            required_periods=3).load(spec.symbol, interval='1h', as_of_utc=clock, update=False)
    assert result.frame.attrs['data_status'].status == 'OK'
    print('Synthetic strict archive integration: OK (no download or archive writes)')


if __name__ == '__main__':
    main()
