"""Headless timezone conversion; construction never performs I/O."""
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd


class TimeService:
    def __init__(self, preferred_timezone="UTC"):
        # Preserve the historical CET setting with European DST semantics.
        self.preferred_timezone = ZoneInfo("Europe/Amsterdam" if preferred_timezone == "CET" else preferred_timezone)

    @classmethod
    def from_settings(cls, path="settings.json"):
        path = Path(path)
        settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return cls(settings.get("preferred_time_zone", "UTC"))

    def now_utc(self):
        return datetime.now(timezone.utc)

    def now_local(self):
        return self.to_local(self.now_utc())

    @staticmethod
    def _aware(dt):
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError("Datetime must be timezone-aware")
        return dt

    def to_local(self, dt):
        return self._aware(dt).astimezone(self.preferred_timezone)

    def to_utc(self, dt):
        return self._aware(dt).astimezone(timezone.utc)

    def convert_dataframe_timezone(self, frame, original_tz=None):
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError("DataFrame index must be a DatetimeIndex")
        result = frame.copy()
        if result.index.tz is None:
            if original_tz is None:
                raise ValueError("original_tz is required for naive dataframe timestamps")
            result.index = result.index.tz_localize(ZoneInfo(original_tz))
        result.index = result.index.tz_convert(self.preferred_timezone)
        return result
