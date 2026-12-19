# Changelog

## 0.2.0 — local package, 19 December 2026

- Add offline comparative/session/temporal analytics under `hdw_market_data.analytics`.
- Extract the accepted `session-comparisons-v2-metric-windows` formulas and metric-specific eligibility without changing acquisition contracts.
- Add explicit direct aligned close-currency normalization; preserve native OHLCV and caller-owned rate inputs.
- Add causal daily/weekly rolling ranks, performance samples, eligible cohorts and descriptive persistence counts.
- Accept explicit supporting evidence; offer lazy optional `hdw_ta` Keltner integration without a new core dependency.
- Separate semantic calculation identity from implementation/artifact provenance. Existing history is not relabelled or spliced across implementations.
- Add synthetic core-only cryptocurrency/equity examples and installed-wheel analytical tests.

Core dependencies and provider extras are unchanged. Source promotion does not install the package into operational environments or publish it.

## 0.1.0 — accepted P3 artifact

Existing acquisition adapters, canonical observations, explicit registries, supplied equity schedules and quality contracts remain compatible. Historical distributions are archived outside the active package directory.
