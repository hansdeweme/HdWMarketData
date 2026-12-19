"""Provider adapters own exchange details; engines never call these adapters."""
from typing import Protocol
from datetime import datetime, timezone, timedelta


class UnsupportedHistorical(RuntimeError):
    pass

import pandas as pd


class DailyHistoryProvider(Protocol):
    def get_daily_history(self, market: str, days: int, *, as_of: datetime) -> pd.DataFrame: ...


class BinanceProvider:
    def __init__(self, client):
        self.client = client

    def get_daily_history(self, market, days, *, as_of):
        rows = self.client._get("/api/v3/klines", {"symbol": market, "interval": "1d",
                      "limit": min(max(days + 5, 60), 1000), "endTime": int(as_of.timestamp() * 1000)})
        if not isinstance(rows, list):
            raise RuntimeError(f"Binance history request failed for {market}")
        parsed = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 7:
                continue
            if int(row[6]) >= int(as_of.timestamp() * 1000):
                continue
            parsed.append({"dt": pd.to_datetime(int(row[0]), unit="ms", utc=True),
                           **dict(zip(("open", "high", "low", "close", "volume"), map(float, row[1:6])))})
        if not parsed:
            return pd.DataFrame()
        return pd.DataFrame(parsed).set_index("dt")


class CoinbaseProvider:
    def __init__(self, client):
        self.client = client

    def get_daily_history(self, market, days, *, as_of):
        frame = self.client.get_coinbase_daily_history(market, days, as_of=as_of)
        if frame is None or frame.empty:
            raise RuntimeError(f"Coinbase returned no usable history for {market}")
        return frame


class CoinStatsProvider:
    def __init__(self, client):
        self.client = client

    def get_metrics(self, *, as_of, dominance_type="24h"):
        # CoinStats exposes current context, not a historical as-of endpoint.
        from .market_dates import utc_as_of
        if abs(datetime.now(timezone.utc) - utc_as_of(as_of)) > timedelta(minutes=15):
            raise UnsupportedHistorical('CoinStats has no historical point-in-time metrics')
        return {"btc_dominance_pct": self.client.get_btc_dominance(type_=dominance_type),
                "fear_and_greed": self.client.get_fear_and_greed_index(),
                "historical": False}


class YahooProvider:
    def __init__(self, client, *, instruments=None):
        if instruments is None:
            raise ValueError('Supply context instruments explicitly; analytical defaults belong to the consumer')
        self.client = client
        self.instruments = dict(instruments)

    def get_macro_data(self, *, as_of, days=7):
        return {key: self.client.get_yahoo_hourly_data(ticker, days=max(days, 45), as_of=as_of)
                for key, ticker in self.instruments.items()}


class HistoricalProvider:
    """In-memory provider for reconstruction; filtering belongs to the service."""
    def __init__(self, histories):
        self.histories = histories

    def get_daily_history(self, market, days, *, as_of):
        return self.histories.get(market, pd.DataFrame()).copy()

    def get_metrics(self, *, as_of, dominance_type='24h'):
        raise UnsupportedHistorical('Historical candle reconstruction has no point-in-time CoinStats context')
