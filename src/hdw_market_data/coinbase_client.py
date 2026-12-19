import logging
# coinbase_client.py
# Copyright (c) 2025, 2026 Hans De Weme
# Licensed under the MIT License (https://opensource.org/licenses/MIT).
#
# Small public-market-data client for Coinbase Exchange candles.
# The client deliberately uses Coinbase-specific attribute and method names so
# it can be combined safely with ``BinanceClient`` through multiple inheritance.
# No API key is required for the public candles endpoint.
#
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Union

import pandas as pd
import requests

# Coinbase API
class CoinbaseClient:
    COINBASE_BASE = "https://api.exchange.coinbase.com"
    DEFAULT_TIMEOUT = 8.0
    MAX_CANDLES_PER_REQUEST = 300

    # Coinbase Exchange candle widths, expressed in seconds.
    GRANULARITIES: Dict[str, int] = {
        "1m": 60,
        "5m": 300,
        "15m": 900,
        "1h": 3600,
        "6h": 21600,
        "1d": 86400,
    }

    def __init__(
        self,
        request_timeout: float = DEFAULT_TIMEOUT,
        retries: int = 3,
        backoff: float = 0.6,
        user_agent: str = "meme-market-monitor/1.0",
    ):
        self.coinbase_session = requests.Session()
        self.coinbase_timeout = request_timeout
        self.coinbase_retries = retries
        self.coinbase_backoff = backoff
        self.coinbase_user_agent = user_agent

    @staticmethod
    def _empty_coinbase_history() -> pd.DataFrame:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    @staticmethod
    def _to_iso8601(value: Union[str, datetime]) -> str:
        if isinstance(value, str):
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()

    def _coinbase_get(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        """Perform a public Coinbase GET request with bounded retries."""
        url = f"{self.COINBASE_BASE}{path}"
        headers = {
            "Accept": "application/json",
            "User-Agent": self.coinbase_user_agent,
        }
        from .http_transport import get_json
        return get_json(self.coinbase_session, url, params=params, headers=headers,
                        timeout=self.coinbase_timeout, retries=self.coinbase_retries,
                        backoff=self.coinbase_backoff, sleep=time.sleep)

    def get_coinbase_candles(
        self,
        product_id: str,
        interval: str = "1d",
        *,
        start: Optional[Union[str, datetime]] = None,
        end: Optional[Union[str, datetime]] = None,
    ) -> Optional[List[list]]:
        """Return raw Coinbase candles for one product and interval."""
        granularity = self.GRANULARITIES.get(interval)
        if granularity is None:
            supported = ", ".join(self.GRANULARITIES)
            logging.getLogger(__name__).warning(
                f"* * * [Coinbase] Unsupported interval {interval!r}. "
                f"Supported: {supported}"
            )
            return None

        params: Dict[str, Any] = {"granularity": granularity}
        if start is not None:
            params["start"] = self._to_iso8601(start)
        if end is not None:
            params["end"] = self._to_iso8601(end)

        rows = self._coinbase_get(
            f"/products/{product_id}/candles",
            params=params,
        )
        if not isinstance(rows, list):
            if rows is not None:
                logging.getLogger(__name__).warning(
                    f"* * * [Coinbase] Unexpected candle response for "
                    f"{product_id}: {rows!r}"
                )
            return None
        return rows

    def get_coinbase_last_completed_candle(
        self,
        product_id: str,
        interval: str = "1d",
    ) -> Optional[Dict[str, Any]]:
        """Return the latest fully completed Coinbase OHLCV candle."""
        granularity = self.GRANULARITIES.get(interval)
        if granularity is None:
            supported = ", ".join(self.GRANULARITIES)
            logging.getLogger(__name__).warning(
                f"* * * [Coinbase] Unsupported interval {interval!r}. "
                f"Supported: {supported}"
            )
            return None

        candles = self.get_coinbase_candles(product_id, interval)
        if not candles:
            return None

        now_utc = int(datetime.now(timezone.utc).timestamp())
        completed = []
        for candle in candles:
            if not isinstance(candle, (list, tuple)) or len(candle) < 5:
                continue
            try:
                bucket_start = int(candle[0])
            except (TypeError, ValueError):
                continue
            if bucket_start + granularity <= now_utc:
                completed.append(candle)

        if not completed:
            logging.getLogger(__name__).warning(f"* * * [Coinbase] No completed {interval} candle for {product_id}")
            return None

        # Coinbase does not guarantee ascending response order.
        latest = max(completed, key=lambda candle: int(candle[0]))
        bucket_start = int(latest[0])
        return {
            "open": float(latest[3]),
            "high": float(latest[2]),
            "low": float(latest[1]),
            "close": float(latest[4]),
            "volume": float(latest[5]) if len(latest) > 5 else None,
            "openTime": bucket_start * 1000,
            "closeTime": (bucket_start + granularity) * 1000,
            "source": "Coinbase",
            "product": product_id,
        }

    def get_coinbase_pct_change(
        self,
        product_id: str,
        interval: str = "1d",
    ) -> Optional[float]:
        candle = self.get_coinbase_last_completed_candle(product_id, interval)
        if not candle or candle["open"] == 0:
            return None
        return (candle["close"] - candle["open"]) / candle["open"] * 100.0

    def get_coinbase_daily_history(
        self,
        product_id: str,
        days: int,
        as_of=None,
    ) -> pd.DataFrame:
        """Return completed daily OHLCV candles as a UTC-indexed DataFrame.

        Coinbase limits a single request to 300 candles. The rotation strategy
        normally asks for 90-180 days, so one request is sufficient. Requests
        above the safe single-call window are capped and reported.
        """
        requested_days = max(int(days), 1)
        safe_days = self.MAX_CANDLES_PER_REQUEST - 5
        if requested_days > safe_days:
            logging.getLogger(__name__).warning(
                f"* * * [Coinbase] Requested {requested_days} daily candles for "
                f"{product_id}; capping the single request at {safe_days}."
            )

        fetch_days = min(max(requested_days + 5, 60), safe_days)
        from .market_dates import utc_as_of
        end = utc_as_of(as_of)
        start = end - timedelta(days=fetch_days)

        rows = self.get_coinbase_candles(
            product_id,
            "1d",
            start=start,
            end=end,
        )
        if not rows:
            return self._empty_coinbase_history()

        now_sec = int(end.timestamp())
        parsed = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                continue
            try:
                bucket_start = int(row[0])
                if bucket_start + self.GRANULARITIES["1d"] > now_sec:
                    continue
                parsed.append(
                    {
                        "dt": pd.to_datetime(bucket_start, unit="s", utc=True),
                        "low": float(row[1]),
                        "high": float(row[2]),
                        "open": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]),
                    }
                )
            except (TypeError, ValueError):
                continue

        if not parsed:
            return self._empty_coinbase_history()

        return (
            pd.DataFrame(parsed)
            .drop_duplicates(subset="dt", keep="last")
            .sort_values("dt")
            .set_index("dt")
            .tail(requested_days)
        )
