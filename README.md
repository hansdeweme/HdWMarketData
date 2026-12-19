# HdWMarketData

HdWMarketData is a headless, research-oriented Python library for caller-defined
instrument identities, injected market-data providers, daily crypto snapshots,
strict research observations, multi-asset comparative/temporal analytics, and quality/provenance diagnostics.

The provisional distribution is `hdw-market-data`, import namespace
`hdw_market_data`, local version `0.2.0`, requiring Python 3.11 or newer.
This is a local development package; name availability and package-wide licensing
are not publication clearance. See [NOTICE.md](NOTICE.md).

## Install and test

Install a locally built wheel in an isolated environment:

```console
python -m pip install ./dist/hdw_market_data-0.2.0-py3-none-any.whl
```

Core dependencies are pandas, numpy, requests and tzdata. `archive` adds the
existing `hdw-crypto-data>=0.5.0` archive integration. Install that capability only
when needed, using `pip install 'hdw-market-data[archive]'` once a distribution is
available, or the equivalent local wheel extra. `crypto` adds
`hdw-crypto-data>=0.7.0` for explicitly selected Coinbase candles/verified totals;
`stocks` adds `hdw-stock-data>=0.1.0` for rolling hourly equity acquisition.

For standalone offline tests, install pytest separately in the isolated test
environment and run `python -m pytest tests -p no:cacheprovider`. Tests require the
package to be installed; they do not add a source directory or sibling repositories
to Python's import path. They use synthetic inputs and mocked providers.

## Caller-defined instruments and offline daily acquisition

```python
from types import SimpleNamespace
import pandas as pd
from hdw_market_data.assets import AssetSpec
from hdw_market_data.market_data_service import MarketDataService

clock = pd.Timestamp('2026-01-04T00:00Z')
instrument = AssetSpec('DEMO:SPOT:COIN:USD', 'demo', 'COINUSD',
    metadata={'asset_class': 'crypto', 'quote_currency': 'USD'})
observations = pd.DataFrame(
    {'open': 10., 'high': 12., 'low': 9., 'close': 11., 'volume': 100.},
    index=pd.date_range('2026-01-01', periods=3, freq='D', tz='UTC'))
provider = SimpleNamespace(get_daily_history=lambda market, days, *, as_of:
                           observations.copy())
snapshot = MarketDataService(asset_registry={instrument.symbol: instrument},
    providers={'demo': provider}).build_snapshot(
        assets=[instrument.symbol], history_days=3, as_of=clock)
assert snapshot.provider_status[instrument.symbol].status == 'OK'
```

`symbol` is a caller-owned identity. Qualify it by provider/venue/quote when needed.
AssetSpec strips labels, uppercases identity and provider market, and lowercases
provider. Uppercasing is a known limitation for case-sensitive market identifiers.
No default investment universe or strategy membership is supplied.

## Research observations and equity semantics

The lowercase OHLCV DataFrame structure remains unchanged. Structural similarity
does not make currencies, volume units, price adjustments, trading sessions or
historical availability equivalent.

Daily MarketSnapshot implements continuous crypto-day semantics. Explicit equity
metadata is rejected there. Equity exploration uses CandleSeries/ResearchDataset;
without a reliable supplied schedule, temporal statuses and completion guarantees
are unavailable. Omitted market metadata retains legacy crypto validation rules.

The existing validator accepts an explicit equity policy and a caller-supplied
expected-bar schedule. It does not supply an exchange calendar. Scheduled close
elapsed is not provider-final completion. Filtering by a historical as_of is not
proof that those prices were available then. Unknown metadata stays unknown.

Run the working synthetic examples after installing the package:

```console
python examples/offline_workflow.py
python examples/archive_integration.py
```

The first demonstrates instrument registration, an injected daily provider,
strict crypto validation and a synthetic equity schedule. The second demonstrates
strict archive integration with an in-memory mocked optional backend by default.
Its explicit `--total-dir` mode reads an existing user-authorized local archive
using the archive extra; it does not download or update data. All default example
runs are deterministic and offline.

## Package relationships and scope

* `hdw_crypto_data` supplies cryptocurrency acquisition and archives; the archive
  adapter already delegates to its strict research API.
* `hdw_stock_data` supplies rolling hourly equity acquisition through an explicit
  adapter; no historical equity or provider-final completion capability is claimed.
* `hdw_market_data` owns instrument mappings, orchestration, observation envelopes,
  temporal consistency and diagnostics. Existing direct provider clients remain.
* `hdw_ta` owns technical analysis. No charting GUI or showcase is included here.

Excel/workbook exports, machine learning, GUI libraries, application charts,
configuration, scoring, scheduling and storage belong to consuming applications.
Those applications must declare their own dependencies during migration; this
package does not supply the former application-oriented dependency groups.

## Explicit backend selection

```python
from hdw_market_data import HdwCoinbaseCandleSource, HdwCoinbaseArchiveSource, YahooStockSource
from hdw_market_data.sources import research_dataset
```

All three accept caller instrument registries. Coinbase sources use the actual
0.7.0 backend's **15m and 1h** capabilities; delegated 1d requests are rejected.
The native Coinbase daily client/provider remains available. The archive source
only reads verified totals; provisioning/building stays explicit in the backend.
The existing Binance arbitrary-range source and strict Binance archive adapter
remain unchanged, including the archive>=0.5.0 dependency floor.

YahooStockSource loads `1h`, 1–730 lookback days, and rejects explicit historical
start/end/as_of requests. It retains the full available stock descriptor,
normalization warnings, nullable trades and missing volume. Without a supplied
schedule it retains observations without an invented temporal status. With a
schedule it uses the existing validator; provider-final completion and historical
availability remain unknown. The native Yahoo context path remains independent.

Use research_dataset to collect acquired series and retain their metadata/status
in the existing ResearchDataset. Capture the common collection clock after
acquisition; it must encompass series clocks. It does not replace per-source
cutoffs or assert simultaneous publication. Missing optional backends raise an
actionable extra-install error; no automatic fallback exists.

After installing the desired local wheel extras, run these synthetic-HTTP examples:

```console
python examples/backend_workflow.py --mode crypto
python examples/backend_workflow.py --mode stocks
python examples/backend_workflow.py --mode mixed
python examples/backend_workflow.py --mode mixed --scheduled-equity
python examples/backend_workflow.py --mode binance
```

These exercise actual installed backend code with mocked HTTP, not live feeds.
The Binance mode uses only core/native code. Current 0.2.0 wheel and source
distributions are kept directly under `dist/`.

See [the public API and semantics](HDW_MARKET_DATA_PUBLIC_API.md) for precise import
paths, the two distinct DataSourceStatus contracts, metadata requirements and
provider limitations. Existing underscored helpers remain for controlled consumer
migration but are not the recommended public interface.
## Comparative and temporal analytics — 0.2.0

```python
from hdw_market_data.analytics import calculate, normalize_currency, rolling_rankings

# universe: caller-owned mapping; dataset: ResearchDataset; bars: explicit schedule
result = calculate(universe, dataset, bars)
history = rolling_rankings(universe, dataset, bars, horizon=5, period=35,
                           sampling='weekly')
```

These pure calculations use only the existing core dependencies. They acquire nothing, create no database or observations, supply no default universe and import no UI/private application. Configure members, benchmark, completed-session horizons and explicit calendar/currency semantics. Missing data remains missing; each metric reports its own required window and coverage. Overall GAPPED quality can coexist with eligible recent-window ranks. Rates must be explicitly supplied to `normalize_currency`; stablecoin parity and converted intrabar OHLC are never assumed.

`keltner_evidence` is a lazy optional integration with a separately installed `hdw_ta`; alternatively pass caller-owned supporting evidence. Core comparisons work without it. See the [public API](HDW_MARKET_DATA_PUBLIC_API.md) for precise structures, units, errors, provenance and comparability rules.

Offline examples after installing the local wheel:

```console
python examples/comparative_workflow.py --kind crypto
python examples/comparative_workflow.py --kind equity
python examples/rolling_workflow.py
```

All example prices/calendars are explicitly synthetic. The 0.2.0 version is the current local package; ownership/licensing, provider-data redistribution, public name availability and publication approval remain separate release gates. Existing acquisition contracts and optional extras are retained below.

