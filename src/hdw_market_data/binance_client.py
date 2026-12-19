# binance_client.py
# Copyright (c) 2025, 2026 Hans De Weme
# Licensed under the MIT License (https://opensource.org/licenses/MIT).
#
# Small public-market-data client for Binance Exchange candles.
# The client deliberately uses Binance-specific attribute and method names so
# it can be combined safely with ``CoinbaseClient`` through multiple inheritance.
# No API key is required for the public candles endpoint.
#
import time, requests
import pandas as pd
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List

class BinanceClient:
    BINANCE_BASE = "https://api.binance.com"
    DEFAULT_TIMEOUT = 6.0

    def __init__(self, request_timeout: float = DEFAULT_TIMEOUT, retries: int = 3, backoff: float = 0.6):
        self.session = requests.Session()
        self.timeout = request_timeout
        self.retries = retries
        self.backoff = backoff

    # low-level GET with retry
    def _get(self, path: str, params: Dict[str, Any]) -> Optional[dict]:
        from .http_transport import get_json
        return get_json(self.session, f"{self.BINANCE_BASE}{path}", params=params,
                        retries=self.retries, backoff=self.backoff, timeout=self.timeout, sleep=time.sleep)

    # robust kline pagination
    def _fetch_klines_all(self, symbol: str, interval: str, start_ms: int, end_ms: int, limit: int = 1000, *, strict: bool = False) -> List[list]:
        interval_ms_map = {
            "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
            "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
            "4h": 14_400_000, "1d": 86_400_000
        }
        if interval not in interval_ms_map:
            raise ValueError(f"Unsupported Binance interval: {interval!r}")
        step = interval_ms_map[interval]
        out, cur = [], start_ms
        while cur < end_ms:
            payload = {"symbol": symbol, "interval": interval, "startTime": cur, "endTime": end_ms, "limit": limit}
            chunk = self._get("/api/v3/klines", payload)
            if strict and not isinstance(chunk, list):
                raise ValueError("Binance returned a non-list candle page")
            if not chunk:
                break
            out.extend(chunk)
            last_open = chunk[-1][0]
            next_cur = last_open + step
            if next_cur <= cur:  # safety
                if strict:
                    raise ValueError("Binance candle pagination made no progress")
                break
            cur = next_cur
            if len(chunk) < limit:
                break
        return out

    # format a timestamp as HH:MM TZ (DST-aware)
    def _fmt_hhmm_tz(self, ts, tz: str = "Europe/Amsterdam") -> str:
        if ts is None or pd.isna(ts):
            return "-"
        ts = pd.Timestamp(ts)
        if ts.tz is None:
            ts = ts.tz_localize("UTC")
        ts_local = ts.tz_convert(tz)
        return ts_local.strftime("%H:%M %Z")
