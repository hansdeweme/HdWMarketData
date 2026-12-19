"""Shared bounded HTTP retries with explicit provider failures.

The filename avoids shadowing Python's http package when working in this repo.
"""
import logging
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    pass


def retry_after_seconds(value):
    try:
        return max(0, float(value))
    except (ValueError, TypeError):
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


def get_json(session, url, *, retries, backoff, timeout, params=None, headers=None, sleep=None):
    sleep = sleep or time.sleep
    attempts = max(int(retries), 1)
    last_error = None
    for attempt in range(1, attempts + 1):
        delay = backoff * attempt
        try:
            response = session.get(url, params=params or {}, headers=headers or {}, timeout=timeout)
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    raise ProviderError(f'{url}: malformed JSON response') from exc
            last_error = f'HTTP {response.status_code}'
            if response.status_code != 429 and not 500 <= response.status_code < 600:
                raise ProviderError(f'{url}: {last_error}')
            if response.status_code == 429:
                retry_after = retry_after_seconds(response.headers.get('Retry-After'))
                if retry_after is not None:
                    delay = retry_after
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_error = str(exc)
        except requests.RequestException as exc:
            raise ProviderError(f'{url}: {exc}') from exc
        if attempt < attempts:
            logger.warning('Provider request retry %s/%s: %s (%s)', attempt, attempts, url, last_error)
            sleep(delay)
    logger.error('Provider request exhausted retries: %s (%s)', url, last_error)
    raise ProviderError(f'{url}: {last_error}; {attempts} attempts exhausted')
