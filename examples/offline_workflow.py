"""Deterministic synthetic examples; no provider network access or file writes."""
from types import SimpleNamespace

import pandas as pd

from hdw_market_data import CandleSeries, ResearchDataset, validate_candle_grid
from hdw_market_data.assets import AssetSpec
from hdw_market_data.market_data_service import MarketDataService


def main():
    clock = pd.Timestamp('2026-01-06T00:00Z')
    instrument = AssetSpec('DEMO:SPOT:COIN:USD', 'demo', 'COINUSD',
                           metadata={'asset_class': 'crypto', 'quote_currency': 'USD'})
    daily = pd.DataFrame({'open': 10., 'high': 12., 'low': 9., 'close': 11., 'volume': 100.},
                         index=pd.date_range('2026-01-03', periods=3, freq='D', tz='UTC'))
    provider = SimpleNamespace(get_daily_history=lambda market, days, *, as_of: daily.copy())
    snapshot = MarketDataService(asset_registry={instrument.symbol: instrument},
                                 providers={'demo': provider}).build_snapshot(
        assets=[instrument.symbol], history_days=3, as_of=clock)
    assert snapshot.provider_status[instrument.symbol].status == 'OK'

    crypto = daily.iloc[:3].copy()
    crypto.index = pd.date_range(clock-pd.Timedelta(hours=3), periods=3, freq='h')
    quality = validate_candle_grid(crypto, interval='1h', as_of=clock, required_periods=3,
                                   market_metadata={'asset_class': 'crypto'})
    assert quality.status == 'OK'

    opens = pd.to_datetime(['2026-01-02T14:30Z', '2026-01-05T14:30Z'])
    closes = opens + pd.Timedelta(hours=1)
    equity = daily.iloc[:2].set_axis(opens)
    metadata = {'asset_class': 'equity', 'timestamp_meaning': 'bar_open',
                'calendar': 'synthetic-two-session-example',
                'completion_guarantee': 'scheduled_close_elapsed',
                'historical_availability': None, 'provider_final': None}
    schedule = {'interval': '1h', 'calendar': metadata['calendar'],
                'source': 'synthetic example, not an actual exchange calendar',
                'coverage_start_utc': opens[0], 'coverage_end_utc': clock,
                'bars': pd.DataFrame({'close_utc': closes}, index=opens)}
    equity_quality = validate_candle_grid(equity, interval='1h', as_of=clock, required_periods=2,
        provider='demo', market_metadata=metadata, expected_schedule=schedule)
    assert equity_quality.status == 'OK'
    series = CandleSeries('DEMO:EXCHANGE:EQUITY:USD', 'EQUITY', 'demo', '1h', equity, clock)
    dataset = ResearchDataset(clock, {series.asset: series}, {series.asset: equity_quality},
        metadata={series.asset: {**metadata, 'schedule_source': schedule['source']}})
    assert dataset.metadata[series.asset]['historical_availability'] is None
    print('Synthetic daily snapshot: OK; crypto research: OK; supplied-schedule equity: OK')


if __name__ == '__main__':
    main()
