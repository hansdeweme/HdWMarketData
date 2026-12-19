# HdWMarketData public API — 0.2.0

This document defines the intended imports of the independent `hdw_market_data`
package. The distribution identity is provisional. The package includes explicitly selected
acquisition adapters without changing native paths, calendars, scoring policies
or the accepted DataFrame model.

## Instruments and routing

```python
from hdw_market_data.assets import AssetSpec, binance_asset
from hdw_market_data.market_data_service import MarketDataService
from hdw_market_data.market_providers import (
    DailyHistoryProvider, BinanceProvider, CoinbaseProvider, CoinStatsProvider,
    YahooProvider, HistoricalProvider, UnsupportedHistorical,
)
```

AssetSpec contains `symbol`, `provider`, `market`, `tags`, and `metadata`.
It strips labels, uppercases symbol and provider market, lowercases provider, and
freezes metadata/tags. Uppercasing is a known limitation for providers with
case-sensitive identifiers. Use distinct caller-owned keys for provider, venue
and quote variants; a bare ticker is not universally unique. Pass an ordinary
mapping keyed by normalized spec.symbol. No default universe is supplied.

The empty `assets.ASSET_REGISTRY` remains only as a legacy compatibility mapping.
It is not a recommended registration API. No private bootstrap is included.
`binance_asset(value, registry=...)` resolves an exact configured key or unique
Binance market alias, rejects ambiguity or an incompatible explicit asset class,
and does not guess a quote suffix.

MarketDataService accepts `asset_registry` and a `providers` mapping whose values
implement `get_daily_history(market, days, *, as_of)`. Existing named
binance_provider/coinbase_provider keywords remain available for controlled
migration; combining them with providers raises. No fallback is introduced.
`build_snapshot` retains assets, history_days, as_of, include_global_metrics,
include_macro, dominance_type and macro_days. One common cutoff and distinct
uppercased identities determine acquisition. Provider failures produce explicit
ERROR statuses with empty histories; unknown identities/configuration errors
raise. HistoricalProvider supplies in-memory histories for offline work.

YahooProvider requires an explicit instruments mapping. An empty mapping selects
nothing. It acquires context observations using the existing Yahoo client; it
does not install private index selections. CoinStats historical context remains
unsupported outside its existing near-current window and is explicitly reported.

## Observation envelopes and statuses

```python
from hdw_market_data import CandleSeries, ResearchDataset, DataSourceStatus
from hdw_market_data.models import STATUS_VALUES, utc_timestamp
from hdw_market_data.market_snapshot import (
    MarketSnapshot, HistoryMap, DataSourceStatus as DailyDataSourceStatus,
    normalize_history, validate_daily_grid,
)
from hdw_market_data.sources import CandleSource, HistoricalDatasetSource
```

CandleSeries owns a defensive copy of the input frame, retains asset/market/
provider/interval/as_of_utc, and returns detached frame copies with coverage
accessors. Construction is not OHLCV validation. ResearchDataset freezes its
histories/status/metadata mappings and requires CandleSeries/research-status
values. It does not acquire data or invent missing market semantics.

MarketSnapshot retains the daily as-of/date, copied histories, provider_status,
asset_metadata, global_metrics and macro_data. HistoryMap returns frame copies.
Daily normalization lowercases columns, interprets naive dates as UTC, normalizes
to UTC midnight, keeps the last duplicate, sorts, excludes the current UTC day,
projects OHLCV and preserves invalid-input markers. Research validation does not
sort, fill, deduplicate or otherwise repair exact observations.

The two DataSourceStatus classes are intentionally distinct:

| Import | Semantics |
|---|---|
| root DataSourceStatus / models.DataSourceStatus | Research interval, aware timestamp coverage, missing_internal_timestamps, contiguous_count; validated status vocabulary |
| market_snapshot.DataSourceStatus | Daily date-string coverage, missing_internal_dates, contiguous_day_count; also used for context-provider states such as UNSUPPORTED_HISTORICAL |

Research vocabulary is OK, SHORT_HISTORY, GAPPED, STALE, INVALID_DATA, MISSING,
ERROR. Validation precedence remains missing -> invalid -> gapped -> stale ->
short history -> OK. A returned status describes the assessment performed, not a
trading recommendation. Import the daily class by its module or an explicit local
alias; do not interchange the two constructors.

CandleSource.load accepts asset, interval, start_utc and as_of_utc.
HistoricalDatasetSource.load also supports optional end_utc and update. These
existing protocols return CandleSeries and permit provider injection. The helper
`sources.observed_series` attaches explicit or validated status to observations;
`sources.failed_series` produces an explicit failure envelope. Helpers remain
available for existing callers, but envelope metadata must also be retained.

## Validation and market-specific semantics

```python
from hdw_market_data import validate_candle_grid
from hdw_market_data.market_snapshot import normalize_history, validate_daily_grid
```

The uniform lowercase OHLCV structure remains unchanged. Numeric/index-compatible
frames need not share currency, volume units, adjustment, sessions, completion or
historical availability. Unknown metadata remains absent or None.

Daily MarketSnapshot, normalize_history and validate_daily_grid implement
continuous crypto-day semantics. Explicit noncrypto metadata is rejected. Omitted
market metadata retains legacy crypto semantics for compatibility; the library
cannot infer an equity policy from columns.

validate_candle_grid accepts frame, interval, optional as_of/required_periods/
provider, market_metadata and expected_schedule. Fixed crypto intervals remain
15m, 1h and 1d. It preserves observation defects, validates finite positive crypto
OHLC and applicable volume, UTC fixed-grid alignment and completed-candle bounds.

Equity exploration uses CandleSeries/ResearchDataset. Without a reliable schedule
and cutoff, temporal quality/completion is unavailable: retain observations and
metadata with an empty temporal status mapping, completion_guarantee=None and
temporal_quality_available=False. Calling the equity validator without required
schedule/cutoff raises; do not fabricate OK, MISSING or STALE to represent an
unavailable assessment.

For supplied-schedule equity validation, metadata must declare asset_class=equity
and timestamp_meaning=bar_open. expected_schedule is an ordinary mapping with
interval, calendar, source, aware coverage_start_utc/coverage_end_utc and a bars
DataFrame indexed by unique ordered aware opens with an aware close_utc column.
If metadata declares a calendar it must match. Coverage must encompass the cutoff
and requested completed-bar count. The caller is responsible for a reliable and
complete schedule, including holidays, DST, early closures and shortened bars.

Only scheduled closes at/before as_of are eligible. Expected bars follow the
schedule, so valid half-hour opens and closed weekends are accepted. Missing
equity volume is allowed; OHLC must be finite/consistent. No exchange calendar is
implemented. Scheduled close elapsed is not provider-final completion. Filtering
by a historical cutoff is not proof of historical data availability, including
late corrections and adjusted historical values. No completed-equity-bar or
historical-equity-acquisition guarantee is advertised.

Metadata belongs in snapshot asset_metadata / ResearchDataset.metadata as well as
any supporting attrs: instrument_id, asset_class, provider/venue, base/quote or
trading_currency, volume_denomination, adjusted, exchange_timezone, calendar,
session_scope, timestamp_meaning, acquisition_cutoff_utc, retrieved_at_utc,
completion_guarantee, temporal_quality_available, historical_availability,
source_provenance and normalization_warnings. These are mapping conventions, not a
replacement schema. The daily service copies explicit provider dataset metadata
and warnings into its snapshot envelope; its retrieval timestamp records receipt
of a provider result, not historical publication proof.

## Time, interval and local-input utilities

```python
from hdw_market_data import normalize_interval, interval_to_timedelta
from hdw_market_data.models import utc_timestamp
from hdw_market_data.market_dates import (
    utc_as_of, completed_date, daily_close, calendar_window, valid_prices, aligned_return,
)
from hdw_market_data.time_service import TimeService
from hdw_market_data.local import load_live_csv
from hdw_market_data.macro_sessions import session_close_minutes, completed_session_metrics
```

utc_timestamp requires aware input; utc_as_of retains its legacy naive-as-UTC
behavior. TimeService uses ZoneInfo, maps CET to Europe/Amsterdam, and supports
explicit settings-file loading. The Yahoo client defaults to UTC without implicit
settings-file lookup. Date/return helpers retain UTC calendar-day meanings; they
are not exchange-session return calculations.

The SPX/VIX session-summary utilities are documented US-index-specific heuristics,
not an authoritative calendar and not the basis of supplied-schedule validation.
No index ticker selection is supplied. load_live_csv reads timestamp/close inputs
without sorting, filling or localizing naive timestamps; downstream policy must
assess them. It is not a full-OHLCV research validator.

## Acquisition clients and archive adapters

```python
from hdw_market_data import BinanceCandleSource, HdwCryptoDataArchiveAdapter
from hdw_market_data.binance_client import BinanceClient
from hdw_market_data.coinbase_client import CoinbaseClient
from hdw_market_data.coinstats_client import CoinStatsClient
from hdw_market_data.yahoo_finance_client import YahooFinanceClient
from hdw_market_data.historical import (
    archive_loader, find_archive_path, load_archive_frame, prepare_archive_source,
)
from hdw_market_data.http_transport import ProviderError
```

These are retained implementations, not new delegation. BinanceCandleSource
supports injected client/registry and completed arbitrary-range crypto candles.
CoinbaseClient retains its existing public candle/daily helpers. CoinStatsClient
accepts an explicit API key or COINSTATS_API_KEY and retains bounded transport and
caching. YahooFinanceClient retains hourly acquisition and explicit settings_path;
its context helpers do not establish new equity availability guarantees.

Strict archive integration is optional and requires hdw-crypto-data>=0.5.0.
Importing core models or the adapter class does not import that optional package;
performing archive operations requires it. Pass a caller registry and explicit
quote metadata/settings. HdwCryptoDataArchiveAdapter.load requires as_of_utc,
retains exact research observations and maps missing files/errors to explicit
statuses. update=False reads existing archives. update=True may build/update;
prepare_archive_source explicitly downloads/prepares Vision archives. Neither is
invoked by default examples. The TA-cleaned loader is not substituted for strict
research loading. Additional backend interfaces are documented below.

Underscored helpers, including client _get/_fetch_klines_all and metadata-freezing
helpers, remain unchanged for controlled downstream migration. They are internal
implementation details, not the recommended new application interface. No helper
or canonical class was removed or duplicated during extraction.

## Selective backends and research composition

```python
from hdw_market_data import HdwCoinbaseCandleSource, HdwCoinbaseArchiveSource, YahooStockSource
from hdw_market_data.sources import research_dataset
```

Optional imports remain lazy. Install `crypto` (hdw-crypto-data>=0.7.0) or `stocks`
(hdw-stock-data>=0.1.0) for these paths. Constructors/imports do not load optional
packages; acquisition does. Missing dependencies name the extra to install. The
independent Binance archive extra remains hdw-crypto-data>=0.5.0.

HdwCoinbaseCandleSource(asset_registry=..., client=None, **client_options).load
accepts asset, interval, aware start_utc/as_of_utc and optional exclusive end_utc.
It uses public CoinbaseClient.iter_windows, including verified empty windows,
converts microsecond open_time into the existing UTC OHLCV index and uses existing
research validation. The actual 0.7.0 backend supports **15m and 1h**, not 1d;
delegated 1d is rejected before acquisition. Whole candles must fit the requested
window and cutoff. Requested run cutoff and the range-specific validation cutoff
are retained separately. No historical-availability guarantee is inferred.

Inject an actual backend client to retain its session/instrumentation, or pass
backend constructor options (including session) to the source. Caller-owned
clients are not closed by the source; clients constructed by it are closed. The
backend sorts and coalesces identical duplicates and strictly rejects conflicting
duplicates/malformed payloads. INVALID_DATA denotes strict response rejection;
ERROR denotes transport/other acquisition failure; verified empty results are
MISSING. These observations cannot preserve defects already removed by the
backend. Metadata records provider/product/base/quote, backend version, window
coverage, retrieval/acquisition clocks and normalization limitations.

HdwCoinbaseArchiveSource(settings, total_dir=..., asset_registry=...,
required_periods=None).load follows the historical-source arguments, reads
provider-aware totals with TotalDatasetLoader.load_research_dataframe and retains
verified metadata. Its 15m/1h range selection keeps whole completed candles.
update=True is explicitly rejected: use backend provisioning/building separately.
No manifest, coverage, checksum or quarantine implementation is duplicated.
Missing files are MISSING, invalid verified totals INVALID_DATA, other failures
ERROR. The native Binance archive adapter is not replaced or given a higher floor.

YahooStockSource(asset_registry=..., loader=None).load accepts asset, interval=1h,
days=1–730, include_prepost=False and optional expected_schedule. Inject the public
YahooStockLoader (itself accepting YahooClient with an instrumented session) for
offline/instrumented use. Explicit start_utc/end_utc/as_of_utc are rejected: this
backend fetches a rolling window ending at its own current clock. A collection
clock cannot turn it into historical acquisition.

The stock DataFrame is retained, including nullable trade counts and missing
volume. Actual descriptor/warnings, exchange, currency, output timezone,
adjustment=False, bounds, rows and retrieval/acquisition information are retained.
The loader descriptor does not expose every original provider metadata field;
unknown exchange timezone and volume units are not inferred. No schedule means
no successful temporal status and temporal_quality_available=False. A supplied
schedule invokes the P1 validator at retrieval time. Eligible scheduled closes are
not provider-final observations; completion_guarantee/provider_final and
historical_availability remain None. No daily crypto normalization is applied.
Backend empty/invalid/transport failures become explicit MISSING/INVALID_DATA/ERROR
statuses rather than unavailable-success assessments.

research_dataset(histories, as_of_utc=...) takes acquired CandleSeries mappings,
extracts each status and market_metadata into the existing frozen ResearchDataset,
and checks identity keys and that the collection clock encompasses series clocks.
It does not reload, revalidate, align publication times or override source
cutoffs. This is the durable metadata boundary; attrs alone must not be discarded
before collection. A mixed equity/crypto dataset can have a crypto quality status
and no equity temporal status when its calendar is unavailable. Native sources
continue to work with their existing frame/status contracts and identity fields.

## Comparative and temporal analytics — additive 0.2.0 API

```python
from hdw_market_data.analytics import (
    CALCULATION_VERSION, calculate, session_context, normalize_currency,
    rolling_rankings, keltner_evidence, implementation_identity,
)
```

These functions require only the existing core dependencies (pandas, numpy, requests and tzdata). They import no UI, SQLite, private application, provider backend or `hdw_ta` during core analytical use. No universe, membership, provider request, observation writer or calendar service is supplied by default. `hdw_market_data.__version__` and installed distribution metadata identify 0.2.0; the semantic calculation identifier remains **`session-comparisons-v2-metric-windows`**.

### Inputs and errors

`calculate(universe, dataset, bars, previous=None, *, supporting_evidence=None, implementation_context=None)` returns a JSON-compatible dictionary. Inputs are explicit:

- `universe['instruments']`: 2–50 unique entries with `symbol`, `provider`, `market`, and `metadata` containing `asset_class`, `calendar`, `quote_currency`, `price_basis`. These identities match the canonical `CandleSeries` and dataset metadata. `AssetSpec` remains the registry contract; callers can project their specs into these ordinary mappings.
- Required `horizons`: ordered unique integers 1–365, counting **completed sessions**; `primary_horizon` is one of them. `benchmark` is a member identity or null. `correlation_window` defaults to 20, independently configurable from 5–365 sessions. Optional nonnegative `weights` cover all members and sum to one. Application fields such as id/name/CSV locations are unnecessary for calculation; if supplied, relevant configuration fields participate in cohort identity.
- `dataset`: canonical `ResearchDataset`, containing exactly the configured member `CandleSeries` values, explicit research `DataSourceStatus` for every member, and compatible asset/calendar/basis/native-quote metadata. Its aware UTC cutoff is the analytical cutoff. Unknown temporal status is not silently treated as OK. The two existing status classes remain distinct; use research statuses here.
- `bars`: a caller-owned DataFrame indexed by unique, ordered, aware hourly **opens**, with aware `close_utc` and chronological date-string `session` columns. Bars close after their opens, at most one hour later; shortened final bars are explicit. Crypto uses complete 24-hour UTC daily schedules and raw prices. Equity uses compatible declared basis/calendar metadata and `universe['schedule']` with `source`, `coverage_start_utc`, `coverage_end_utc`; no filename is needed. This is the existing supplied-schedule convention, with the `bars` data passed separately.

The caller selects schedule/lookback coverage and supplies authoritative equity holidays, DST and shortened sessions. This API does not infer a holiday calendar or apply an application's lookback setting automatically. A session is aggregated only when its final scheduled close is at/before cutoff. Every required native hourly OHLC must exist; a missing bar makes that session missing, not shorter. No filling, sorting, deduplication, stale carry-forward or total-return adjustment occurs. Native timestamp/order/bounds and price integrity are checked using existing validation. Retained later rows are excluded from the requested completed window and never contribute to earlier metrics; their presence does not claim historical provider availability.

Bad/missing configuration fields raise `ValueError` or `KeyError`; wrong object types may raise `TypeError`. Invalid native observations or supplied fundamental source failures disqualify the affected series rather than entering ranks. No fully closed session raises `ValueError`. Missing numerical results are `None`, never zero or an arbitrary last-place rank. A missing optional TA installation raises an actionable `ImportError` only when `keltner_evidence` is explicitly invoked.

`session_context(universe, dataset, bars, cutoff=None)` exposes the same preparation boundary: `(prices, native_session_ohlc, quality, sessions, session_closes)`. `prices` is a session-indexed analytical-close DataFrame; native OHLC is a symbol-to-DataFrame mapping. Quality retains overall source status, missing sessions and conversion diagnostics. The optional aware cutoff cannot exceed the dataset cutoff. These returned Pandas objects are analysis outputs; native `CandleSeries` inputs remain defensively owned and unchanged.

### Explicit analytical currency

Without conversion, members must share a native quote. To use another currency, configure `analytical_currency` and `conversions`: one entry per differing native currency, with `symbol`, provider, market, `from_currency`, and metadata declaring that currency as `base_asset` and the analytical currency as `quote_currency`. Supply native members **and** configured rate series/statuses/metadata in the canonical dataset, then explicitly call:

```python
normalized = normalize_currency(universe, native_and_rates)
result = calculate(universe, normalized, bars)
```

`normalize_currency` returns a new member-only `ResearchDataset`, preserving native OHLCV and adding `analytical_close(t) = native_close(t) × direct_rate_close(t)` at exactly matching hourly opens. The caller still owns the original rate series and its provenance. Matching provider/market/direction/quote are checked; invalid/missing rates make affected closes unavailable. There is no implicit inversion, alternate provider, nearest-time match or assumed USD/USDT parity. No supposedly exact converted OHLC high/low is created by multiplying independent intrabar extremes. The proven conversion path uses crypto hourly direct rates and a common UTC calendar; cross-calendar currency alignment is not introduced. A completed session's comparable close uses the rate aligned with its final scheduled bar, after all native bars qualify.

Metadata records analytical/native currencies, the rate-series identity, explicit alignment method, missing aligned-rate counts, source status and native technical currency. Store original input/rate frames and acquisition metadata yourself; the function does not implement a provenance database. All comparison/wealth/correlation/close-recovery calculations use analytical closes. Supporting OHLC indicators use native OHLC/quote.

### Results, units and eligibility

`calculate` preserves the accepted P5A.2 structures: `metrics`, `metric_eligibility`, `quality`, `ranking`, `breadth`, `breadth_status`, `indexed`, `relative_indexed`, `correlations`, `divergence`, `drawdowns`, optional `portfolio_index`, effective/session-close context and prior-comparison fields.

| Result | Meaning |
|---|---|
| `returns_pct[str(h)]` | `100 × (P(t)/P(t-h) − 1)`, requiring every h+1 expected close |
| `relative_pp[str(h)]` | Absolute return minus benchmark return, **percentage points**; equals absolute return without a benchmark |
| Indexed / relative wealth | 100-based common valid anchor; relative wealth is `100 × indexed_asset / indexed_benchmark`, not subtractive excess return |
| Rank / breadth | Descending primary relative return; symbol tie-break, benchmark excluded; configured and eligible denominators remain explicit |
| Relative momentum | Short relative return / short horizon minus long relative return / long horizon, pp/session; both windows must qualify |
| Drawdown / recovery | Close-based full-loaded-window running peak, worst close drawdown and clipped loss-recovered fraction; no drawdown or missing required coverage makes recovery unavailable |
| Correlation / divergence | Pearson paired session returns without filling; recent configured window versus preceding same-length window; at least five valid pairs each |
| Optional weighted index | Initial-weighted sum of member indices with no missing-member renormalization, rebalancing or execution model |

Each metric reports window start/end, expected/available/minimum observations, ELIGIBLE/UNAVAILABLE, partial coverage and exclusion reason. GAPPED overall quality does not invalidate a complete unrelated recent window. Both asset and benchmark must qualify for relative ranks; paired evidence counts both legs. Zero eligible breadth is unavailable, not market weakness. Full-window drawdown/recovery remains strict. Partial correlation is explicitly counted; constant paired returns produce unavailable correlation.

For native supporting Keltner evidence, call `packet = keltner_evidence(universe, dataset, bars)` and pass `supporting_evidence=packet` to `calculate`. This optional function lazily uses a separately installed `hdw_ta`, requires full loaded native session OHLC and at least 20 sessions, and returns `{'values': {symbol: bool_or_None}, 'identity': {...}}`. Explicit caller-owned evidence can use the same structure; values must be bool or None, with the provider/version/source identity supplied by the caller. Missing evidence is reported as unavailable. No indicator influences ranks or breadth. No new compulsory dependency or provider extra is introduced.

### Causal rolling exploration and caller-owned history

`rolling_rankings(universe, dataset, bars, *, horizon=None, period=60, sampling='weekly', symbols=None, benchmark=None, relative=True, implementation_context=None)` reconstructs historical samples from supplied prices, without acquisition or persistence. Horizon defaults to primary; period is 1–365 completed sessions; sampling is daily or weekly. The optional benchmark must be a configured member, and selected symbols must be members. `relative=False` selects absolute returns. Weekly seven-calendar-day periods end on the latest completed session weekday, selecting the last available session per period.

The return contains `origin='RECONSTRUCTED'`, `persistent_observations_created=0`, settings, identity, sampled rows and descriptive first-place/eligible sample counts. Each row has its effective session/cutoff, eligible cohort, ranking, missing-preserving ranks, return/excess-return values, required-window evidence, comparable adjacent rank changes and a cohort note. Only the current sampled window's earlier/current prices enter its return. Cohort changes suppress adjacent rank comparisons. Counts describe the available samples; they are not predictive probabilities.

`previous` in `calculate` is an explicit sequence of caller-owned analytical envelopes with `comparison_key`, aware `cutoff_utc`, actual `recorded_at_utc`, stable `id` and `analytics`. Only matching keys and strictly earlier cutoffs contribute, at most five distinct cutoffs; duplicate clicks are not extra evidence. Callers must select the appropriate actual-recorded or reconstructed chain before passing it. The library has no current observation origin, recording clock or persistence operation and does not manufacture RECORDED events. The Explorer remains responsible for origin separation, revision storage, actual timestamps and immutable historical selection.

### Identity and compatibility

The semantic policy identifier is unchanged. `semantic_comparison_key` hashes analytical configuration and eligible cohort; CSV paths/display name/offline cutoff/schedule document are excluded as before, while calendar-rule identity remains metadata. `implementation_identity()` separately reports package/version, implementation/validation source hashes, available installed artifact hash, supporting-evidence identity and caller context. `comparison_key` combines semantic and implementation identity. `rolling_rankings` also includes its settings and retained-price identity.

Moving source into the installed package changes implementation/artifact identities and legitimately begins a new comparison chain. Do not equate old/new keys, silently remap prior observations or rewrite history. Semantic mathematical equivalence is checked independently of these provenance changes. Raw-price comparisons exclude dividends, fees and execution effects; Yahoo remains rolling-only, supplied equity closes are not provider-final guarantees, and historical source/publication availability remains unknown. No acquisition API, canonical class, status vocabulary, DataFrame contract or existing provider extra is removed or replaced in 0.2.0.

The source distribution includes compact **synthetic** crypto/equity examples (`examples/comparative_workflow.py --kind crypto|equity`) and `examples/rolling_workflow.py`, executable against the installed core-only wheel. No retained real provider data, Explorer configuration/database or private portfolio default belongs in public distributions. Ownership/licensing, provider-data redistribution, public name availability and publication approval remain separate P5B gates.
