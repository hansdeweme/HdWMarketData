"""Caller-owned instrument identities; no analytical universes or market defaults."""
from dataclasses import dataclass, field

from .models import _freeze


@dataclass(frozen=True)
class AssetSpec:
    symbol: str
    provider: str
    market: str
    tags: frozenset[str] = frozenset()
    metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        for name in ('symbol', 'provider', 'market'):
            value = str(getattr(self, name)).strip()
            if not value:
                raise ValueError(f'{name} must not be empty')
            object.__setattr__(self, name, value.lower() if name == 'provider' else value.upper())
        object.__setattr__(self, 'tags', frozenset(self.tags))
        object.__setattr__(self, 'metadata', _freeze(self.metadata))

# Empty legacy compatibility mapping. New callers pass their own mappings;
# no application bootstrap or default instrument universe is provided.
ASSET_REGISTRY = {}


def binance_asset(value, *, registry=None):
    registry = ASSET_REGISTRY if registry is None else registry
    symbol = str(value).strip().upper()
    if symbol in registry:
        spec = registry[symbol]
    else:
        matches = [spec for spec in registry.values()
                   if spec.provider == 'binance' and spec.market == symbol]
        if len(matches) != 1:
            raise ValueError(f'Unknown or ambiguous Binance instrument {value!r}; supply its registry key')
        spec = matches[0]
    if spec.provider != "binance":
        raise ValueError(f"{symbol} uses {spec.provider} ({spec.market}); this source supports Binance only")
    if spec.metadata.get('asset_class') not in (None, 'crypto'):
        raise ValueError('This source requires a cryptocurrency instrument')
    return spec
