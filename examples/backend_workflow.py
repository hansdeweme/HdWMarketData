"""Actual public backend code with synthetic HTTP; no live endpoints or files."""
import argparse
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import requests

from hdw_market_data import HdwCoinbaseCandleSource, YahooStockSource, BinanceCandleSource
from hdw_market_data.assets import AssetSpec
from hdw_market_data.binance_client import BinanceClient
from hdw_market_data.sources import research_dataset


def response(payload):
    item = requests.Response()
    item.status_code, item._content = 200, json.dumps(payload).encode()
    item._content_consumed = True
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['crypto', 'stocks', 'mixed', 'binance'], default='mixed')
    parser.add_argument('--scheduled-equity', action='store_true')
    args = parser.parse_args()
    cutoff = pd.Timestamp(datetime.now(timezone.utc)).floor('h')
    histories = {}
    if args.mode in ('crypto', 'mixed'):
        try:
            from hdw_crypto_data import CoinbaseClient
        except ImportError as exc:
            raise SystemExit('Install hdw-market-data[crypto] for this example') from exc
        coin = AssetSpec('COINBASE:SPOT:ALPHA:USD', 'coinbase', 'ALPHA-USD',
                         metadata={'asset_class': 'crypto', 'quote_currency': 'USD'})
        rows = [[int(stamp.timestamp()), 9., 12., 10., 11., 100.]
                for stamp in pd.date_range(cutoff-pd.Timedelta(hours=2), periods=2, freq='h')]
        session = SimpleNamespace(get=Mock(return_value=response(rows)))
        with CoinbaseClient(session=session, max_attempts=1, min_request_interval=0) as client:
            histories[coin.symbol] = HdwCoinbaseCandleSource(asset_registry={coin.symbol: coin}, client=client).load(
                coin.symbol, interval='1h', start_utc=cutoff-pd.Timedelta(hours=2), as_of_utc=cutoff)
        assert histories[coin.symbol].frame.attrs['data_status'].status == 'OK'
    if args.mode in ('stocks', 'mixed'):
        try:
            from hdw_stock_data import YahooStockLoader
            from hdw_stock_data.yahoo_client import YahooClient
        except ImportError as exc:
            raise SystemExit('Install hdw-market-data[stocks] for this example') from exc
        stock = AssetSpec('YAHOO:EXCHANGE:EQUITY:USD', 'yahoo', 'EQUITY', metadata={'asset_class': 'equity'})
        first = cutoff.normalize()-pd.Timedelta(days=1)+pd.Timedelta(hours=14, minutes=30)
        opens = pd.date_range(first, periods=2, freq='h')
        payload = {'chart': {'error': None, 'result': [{'meta': {'currency': 'USD', 'exchangeName': 'SYNTHETIC'},
            'timestamp': [int(stamp.timestamp()) for stamp in opens],
            'indicators': {'quote': [{'open': [10., 10.], 'high': [12., 12.], 'low': [9., 9.],
                                    'close': [11., 11.], 'volume': [None, 100.]}]}}]}}
        session = SimpleNamespace(get=Mock(return_value=response(payload)), headers={})
        loader = YahooStockLoader(YahooClient(session=session, max_retries=1))
        schedule = None
        if args.scheduled_equity:
            schedule = {'calendar': 'synthetic', 'source': 'synthetic example, not an actual exchange calendar',
                'interval': '1h', 'coverage_start_utc': first, 'coverage_end_utc': cutoff+pd.Timedelta(days=1),
                'bars': pd.DataFrame({'close_utc': opens+pd.Timedelta(hours=1)}, index=opens)}
        histories[stock.symbol] = YahooStockSource(asset_registry={stock.symbol: stock}, loader=loader).load(
            stock.symbol, days=7, expected_schedule=schedule)
    if args.mode == 'binance':
        coin = AssetSpec('BINANCE:SPOT:ALPHA:USD', 'binance', 'ALPHAUSD', metadata={'asset_class': 'crypto'})
        rows = [[int(stamp.timestamp()*1000), 10., 12., 9., 11., 100.,
                 int((stamp+pd.Timedelta(hours=1)).timestamp()*1000)-1, 0., 0, 0., 0., 0.]
                for stamp in pd.date_range(cutoff-pd.Timedelta(hours=2), periods=2, freq='h')]
        client = BinanceClient(retries=1)
        client.session.close()
        client.session = SimpleNamespace(get=Mock(return_value=response(rows)))
        histories[coin.symbol] = BinanceCandleSource(client=client, asset_registry={coin.symbol: coin}).load(
            coin.symbol, interval='1h', start_utc=cutoff-pd.Timedelta(hours=2), as_of_utc=cutoff)
        assert histories[coin.symbol].frame.attrs['data_status'].status == 'OK'
    dataset = research_dataset(histories, as_of_utc=datetime.now(timezone.utc))
    for symbol, series in dataset.histories.items():
        print(symbol, series.rows, dataset.statuses[symbol].status if symbol in dataset.statuses
              else 'observations retained; temporal quality unavailable')
    print('Common collection clock retained; provider publication times and guarantees remain distinct.')


if __name__ == '__main__':
    main()
