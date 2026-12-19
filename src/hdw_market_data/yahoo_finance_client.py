# yahoo_finance_client.py
# Copyright (c) 2025, 2026 Hans De Weme
# Licensed under the MIT License (https://opensource.org/licenses/MIT).
#
# Yahoo Finance chart client used for the macro sentiment indicators
#
from __future__ import annotations
import time
from datetime   import datetime, timedelta, timezone
from zoneinfo   import ZoneInfo
from typing     import Any, Dict, Optional
import pandas as pd
import requests
# local imports
from .time_service import TimeService

class YahooFinanceClient:
    # Small Yahoo Finance chart client with isolated transport configuration

    YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"
    DEFAULT_TIMEOUT = 10.0
    DEFAULT_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

    def __init__(self, request_timeout: float = DEFAULT_TIMEOUT, retries: int = 3, backoff: float = 3.0, user_agent: str = DEFAULT_USER_AGENT, settings_path: str | None = None,) -> None:
        self.yahoo_session = requests.Session()
        self.yahoo_timeout = float(request_timeout)
        self.yahoo_retries = max(int(retries), 1)
        self.yahoo_backoff = max(float(backoff), 0.0)
        self.yahoo_user_agent = user_agent
        self.yahoo_settings_path = settings_path
        self.settings_path = settings_path

    def _yahoo_chart_get(self, ticker: str, params: Dict[str, Any],) -> Optional[Dict[str, Any]]:
        # Retrieve one Yahoo chart response with bounded rate-limit retries
        url = f"{self.YAHOO_CHART_BASE}/{ticker}"
        headers = {"User-Agent": self.yahoo_user_agent}
        from .http_transport import get_json, ProviderError
        payload = get_json(self.yahoo_session, url, params=params, headers=headers,
                           timeout=self.yahoo_timeout, retries=self.yahoo_retries,
                           backoff=self.yahoo_backoff, sleep=time.sleep)
        if not isinstance(payload, dict):
            raise ProviderError('Yahoo response must be a JSON object')
        return payload

    def get_yahoo_hourly_data(self, ticker: str, column: str = "close", days: int = 730, as_of=None, ) -> Optional[pd.DataFrame]:
        # Download Yahoo hourly market data and convert it to the configured TZ
        requested_days = max(int(days), 1)
        from .market_dates import utc_as_of
        cutoff = utc_as_of(as_of)
        end_time = int(cutoff.timestamp())
        start_time = int((cutoff - timedelta(days=requested_days)).timestamp())
        params = {
            "period1": start_time,
            "period2": end_time,
            "interval": "1h",
            "includePrePost": "false",
            "events": "div,splits",
        }
        data = self._yahoo_chart_get(ticker, params)
        if not data:
            return None
        try:
            chart = data.get("chart") or {}
            chart_error = chart.get("error")
            if chart_error:
                raise ValueError(chart_error)
            results = chart.get("result") or []
            if not results:
                raise ValueError("Yahoo chart result is empty")
            result = results[0]
            timestamps = result.get("timestamp") or []
            indicators = result.get("indicators") or {}
            quotes = indicators.get("quote") or []
            if not timestamps or not quotes:
                raise ValueError("Yahoo response contains no timestamp/quote data")
            quote = quotes[0]
            frame = pd.DataFrame({"dt": pd.to_datetime(timestamps, unit="s", utc=True)})
            if column == "all":
                for key in ("open", "high", "low", "close", "volume"):
                    values = quote.get(key)
                    if values is not None:
                        frame[key] = values
                frame["number_of_trades"] = 0.0
            else:
                values = quote.get(column)
                # Preserve the old helper's behaviour for arbitrary output names: when the requested key is unavailable, use close values.
                if values is None:
                    values = quote.get("close")
                frame[column] = values
            frame.dropna(inplace=True)
            frame.sort_values("dt", inplace=True)
            frame.set_index("dt", inplace=True)
            # Yahoo chart timestamps are Unix epoch seconds, explicitly UTC.
            service = TimeService.from_settings(self.settings_path) if self.settings_path is not None else TimeService()
            frame = service.convert_dataframe_timezone(frame)
            return frame
        except Exception as exc:
            from .http_transport import ProviderError
            raise ProviderError(f"Failed to parse Yahoo Finance data for {ticker}: {exc}") from exc

    # Backward-compatible name used by the existing sentiment monitor.
    def _get_yahoo_hourly_data(self, ticker: str, colmn: str, days: int = 730,) -> Optional[pd.DataFrame]:
        return self.get_yahoo_hourly_data(ticker, column=colmn, days=days)

    def get_extraneous_trends(self, days: int = 7) -> Dict[str, float]:
        # Return S&P 500 and VIX percentage changes over the requested window.
        results: Dict[str, float] = {}
        instruments = {"spx_change": "^GSPC", "vix_change": "^VIX",}
        for result_key, ticker in instruments.items():
            frame = self.get_yahoo_hourly_data(ticker, "close", days=days)
            if frame is None or len(frame) <= 2:
                continue
            start_value = float(frame["close"].iloc[0])
            end_value = float(frame["close"].iloc[-1])
            if start_value != 0:
                results[result_key] = round(100.0 * (end_value - start_value) / start_value, 2, )
        return results
