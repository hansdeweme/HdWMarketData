# coinstats_client.py
# Copyright (c) 2025, 2026 Hans De Weme
# Licensed under the MIT License (https://opensource.org/licenses/MIT).
#
# Public CoinStats insight client used by the meme market monitors.
# CoinStats API client with independent transport state and caching.
#    The client keeps CoinStats-specific attributes prefixed with ``coinstats_`` so
#    it can safely be combined with the Binance, Coinbase and Yahoo clients through  multiple inheritance.
#    API-key resolution order:
#      1. ``api_key=...`` passed to the constructor;
#      2. the ``COINSTATS_API_KEY`` environment variable;
#      3. no key (the request will normally be rejected by protected endpoints).
#
from __future__ import annotations
import logging
import os
import time
from typing import Any, Dict, Optional, Tuple
import requests

# CoinStats API client
class CoinStatsClient:
    COINSTATS_BASE = "https://openapiv1.coinstats.app"
    DEFAULT_TIMEOUT = 8.0
    DEFAULT_CACHE_SEC = 600

    def __init__(self, api_key: Optional[str] = None, request_timeout: float = DEFAULT_TIMEOUT, retries: int = 3,  backoff: float = 0.6,
                 cache_sec: int = DEFAULT_CACHE_SEC, user_agent: str = "meme-market-monitor/1.0", ) -> None:
        self.coinstats_session = requests.Session()
        self.coinstats_timeout = float(request_timeout)
        self.coinstats_retries = max(int(retries), 1)
        self.coinstats_backoff = max(float(backoff), 0.0)
        self.coinstats_cache_sec = max(int(cache_sec), 0)
        self.coinstats_user_agent = user_agent
        self._coinstats_key = api_key or os.getenv("COINSTATS_API_KEY", "")
        self._coinstats_cache: Dict[str, Tuple[float, Any]] = {}

    def set_coinstats_api_key(self, api_key: Optional[str] = None) -> None:
        # Set or refresh the API key without rebuilding the client
        self._coinstats_key = api_key or os.getenv("COINSTATS_API_KEY", "")

    def clear_coinstats_cache(self) -> None:
        self._coinstats_cache.clear()

    def _coinstats_get(self, path: str, params: Optional[Dict[str, Any]] = None, cache_sec: Optional[int] = None, ) -> Optional[Dict[str, Any]]:
       # Perform a CoinStats GET request with bounded retries and caching.
        ttl = self.coinstats_cache_sec if cache_sec is None else max(int(cache_sec), 0)
        normalized_params = params or {}
        url = f"{self.COINSTATS_BASE}{path}"
        cache_key = f"{url}|{sorted(normalized_params.items())}"
        now = time.time()
        if ttl:
            cached = self._coinstats_cache.get(cache_key)
            if cached and now - cached[0] < ttl:
                return cached[1]
        headers = {"Accept": "application/json", "User-Agent": self.coinstats_user_agent,}
        if self._coinstats_key:
            headers["X-API-KEY"] = self._coinstats_key
        from .http_transport import get_json, ProviderError
        payload = get_json(self.coinstats_session, url, headers=headers, params=normalized_params,
                           timeout=self.coinstats_timeout, retries=self.coinstats_retries,
                           backoff=self.coinstats_backoff, sleep=time.sleep)
        if not isinstance(payload, dict):
            raise ProviderError('CoinStats response must be a JSON object')
        if ttl:
            self._coinstats_cache[cache_key] = (now, payload)
        return payload

    def get_btc_dominance(self, type_: str = "24h") -> Optional[float]:
        """Return the latest BTC-dominance percentage for a CoinStats period."""
        data = self._coinstats_get("/insights/btc-dominance", params={"type": type_},)
        if not data:
            return None
        series = (data.get("data") or (data.get("result") or {}).get("data") or data.get("btcDominance"))
        try:
            if isinstance(series, list) and series:
                last = series[-1]
                if isinstance(last, (list, tuple)) and len(last) >= 2:
                    return float(last[1])
                if isinstance(last, dict):
                    for key in ("percentage", "value", "dominance"):
                        if key in last:
                            return float(last[key])
            if isinstance(series, (int, float, str)):
                return float(series)
        except (TypeError, ValueError):
            pass
        logging.getLogger(__name__).warning("* * * [CoinStats] btc-dominance: unexpected payload shape")
        return None

    def get_fear_and_greed_index(self) -> Dict[str, Any]:
        """Return the latest CoinStats Fear & Greed value and classification."""
        data = self._coinstats_get("/insights/fear-and-greed")
        if not data:
            logging.getLogger(__name__).warning("* * * [CoinStats] ⚠️ No response from Fear & Greed endpoint.")
            return {"value": None, "classification": "Unavailable"}
        current = data.get("now")
        if not isinstance(current, dict):
            logging.getLogger(__name__).warning("* * * [CoinStats] ⚠️ Unexpected F&G payload structure.")
            return {"value": None, "classification": "Unavailable"}
        raw_value = current.get("value")
        try:
            value = int(raw_value) if raw_value is not None else None
        except (TypeError, ValueError):
            value = None
        classification = current.get("value_classification", current.get("classification", "Unavailable"),)
        return {"value": value, "classification": classification}
