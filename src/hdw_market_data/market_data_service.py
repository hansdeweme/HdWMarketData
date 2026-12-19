"""Only acquisition/routing boundary; one cutoff and one fetch per asset."""
import math
from datetime import datetime, timezone
import pandas as pd

from .market_dates import utc_as_of, completed_date
from .market_snapshot import MarketSnapshot, DataSourceStatus, normalize_history, validate_daily_grid
from .market_providers import UnsupportedHistorical



class MarketDataService:
    def __init__(self, *, asset_registry, binance_provider=None, coinbase_provider=None,
                 coinstats_provider=None, yahoo_provider=None, providers=None):
        if providers is not None and (binance_provider is not None or coinbase_provider is not None):
            raise ValueError('Supply providers or legacy provider keywords, not both')
        self.asset_registry = dict(asset_registry)
        if any(key != spec.symbol for key, spec in self.asset_registry.items()):
            raise ValueError('Registry keys must match normalized instrument identities')
        self.providers = (dict(providers) if providers is not None else
                          {"binance": binance_provider, "coinbase": coinbase_provider})
        self.coinstats_provider = coinstats_provider
        self.yahoo_provider = yahoo_provider

    def build_snapshot(self, *, assets, history_days, as_of=None, include_global_metrics=False,
                       include_macro=False, dominance_type="24h", macro_days=7):
        as_of = utc_as_of(as_of)
        histories, statuses, metadata = {}, {}, {}
        for asset in sorted(set(str(a).upper() for a in assets)):
            if asset not in self.asset_registry:
                raise ValueError(f"Unknown asset {asset!r} requested for snapshot")
            spec = self.asset_registry[asset]
            metadata[asset] = {**getattr(spec, 'metadata', {}),
                               "instrument_id": spec.symbol,
                               "provider": spec.provider, "market": spec.market,
                               "acquisition_cutoff_utc": as_of.isoformat()}
            if metadata[asset].get('asset_class') not in (None, 'crypto'):
                raise ValueError('Daily snapshots use continuous crypto days; use ResearchDataset for equity exploration')
            try:
                raw = self.providers[spec.provider].get_daily_history(spec.market, history_days, as_of=as_of)
                metadata[asset]['retrieved_at_utc'] = datetime.now(timezone.utc).isoformat()
                metadata[asset]['completion_guarantee'] = 'completed_utc_day'
                if isinstance(raw, pd.DataFrame):
                    if 'dataset_metadata' in raw.attrs:
                        metadata[asset]['source_provenance'] = raw.attrs['dataset_metadata']
                    if 'normalization_warnings' in raw.attrs:
                        metadata[asset]['normalization_warnings'] = raw.attrs['normalization_warnings']
                frame = normalize_history(raw, as_of=as_of, days=history_days,
                                          market_metadata=metadata[asset])
                histories[asset] = frame
                latest = frame.index[-1] if len(frame) else None
                stale = latest is not None and latest < completed_date(as_of)
                quality = validate_daily_grid(frame, as_of=as_of, required_days=history_days)
                status = quality.pop('status')
                quality.pop('row_count')
                statuses[asset] = DataSourceStatus(spec.provider, status, len(frame), latest, stale, **quality)
            except Exception as exc:
                histories[asset] = normalize_history(None, as_of=as_of, days=history_days)
                statuses[asset] = DataSourceStatus(spec.provider, "ERROR", error=str(exc))
        metrics, macro = {}, {}
        if include_global_metrics:
            try:
                metrics = self.coinstats_provider.get_metrics(as_of=as_of, dominance_type=dominance_type)
                available = metrics.get("btc_dominance_pct") is not None and metrics.get("fear_and_greed", {}).get("value") is not None
                statuses["coinstats"] = DataSourceStatus("coinstats", "OK" if available else "MISSING")
            except UnsupportedHistorical as exc:
                metrics = {'btc_dominance_pct': None, 'fear_and_greed': {'value': None, 'classification': 'Unavailable'}}
                statuses['coinstats'] = DataSourceStatus('coinstats', 'UNSUPPORTED_HISTORICAL', error=str(exc))
            except Exception as exc:
                metrics = {}
                statuses["coinstats"] = DataSourceStatus("coinstats", "ERROR", error=str(exc))
        if include_macro:
            try:
                raw_macro = self.yahoo_provider.get_macro_data(as_of=as_of, days=macro_days)
                for key, frame in raw_macro.items():
                    if frame is None or frame.empty:
                        statuses[key] = DataSourceStatus("yahoo", "MISSING")
                        continue
                    frame = frame.copy()
                    frame.index = pd.to_datetime(frame.index, utc=True)
                    frame = frame.loc[frame.index <= pd.Timestamp(as_of)].sort_index()
                    close = pd.to_numeric(frame["close"], errors="coerce").dropna()
                    if len(close) > 2 and close.iloc[0] != 0:
                        macro[key + "_change"] = round(100 * (close.iloc[-1] - close.iloc[0]) / close.iloc[0], 2)
                    from .macro_sessions import completed_session_metrics
                    macro.update(completed_session_metrics(frame, key, as_of=as_of))
                    statuses[key] = DataSourceStatus("yahoo", "OK" if len(close) else "MISSING", len(close), close.index[-1] if len(close) else None)
            except Exception as exc:
                statuses["yahoo"] = DataSourceStatus("yahoo", "ERROR", error=str(exc))
        return MarketSnapshot(as_of, histories, metrics, macro, statuses, metadata)
