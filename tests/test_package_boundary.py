"""Focused installed-package and optional-capability boundary checks."""
import ast
import builtins
from importlib.metadata import distribution
from pathlib import Path
import sys

import pytest

import hdw_market_data
from hdw_market_data.assets import ASSET_REGISTRY, AssetSpec
from hdw_market_data.historical import archive_loader


def test_independent_installed_import_and_empty_registry():
    assert distribution('hdw-market-data').version == '0.2.0'
    assert Path(hdw_market_data.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert ASSET_REGISTRY == {}
    assert 'meme_market_data' not in sys.modules
    assert 'asset_registry' not in sys.modules


def test_generic_modules_do_not_import_private_applications():
    forbidden = {'meme_market_data', 'meme_sentiment', 'meme_cross_day_cycle',
                 'meme_weekly_pattern', 'asset_registry', 'analysis_orchestrator', 'strategy_config'}
    for path in Path(hdw_market_data.__file__).parent.glob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            names = ([node.module or ''] if isinstance(node, ast.ImportFrom) else
                     [entry.name for entry in node.names] if isinstance(node, ast.Import) else [])
            assert not any(name.split('.')[0] in forbidden for name in names), path.name


def test_core_and_adapter_import_without_optional_archive_backend(monkeypatch):
    original_import = builtins.__import__

    def without_archive(name, *args, **kwargs):
        if name == 'hdw_crypto_data' or name.startswith('hdw_crypto_data.'):
            raise ModuleNotFoundError('Optional archive backend unavailable', name=name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', without_archive)
    from hdw_market_data import CandleSeries, HdwCryptoDataArchiveAdapter
    assert CandleSeries is hdw_market_data.CandleSeries
    assert HdwCryptoDataArchiveAdapter.__module__ == 'hdw_market_data.historical'
    spec = AssetSpec('DEMO:SPOT:COIN:USD', 'binance', 'COINUSD',
                     metadata={'quote_currency': 'USD'})
    with pytest.raises(ModuleNotFoundError, match='Optional archive backend'):
        archive_loader(spec.symbol, total_dir='.', asset_registry={spec.symbol: spec})
