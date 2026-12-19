"""Small offline checks of the new installed public analytical boundary."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import runpy
import sys
import numpy as np
import pandas as pd
import pytest
from hdw_market_data import CandleSeries,DataSourceStatus,ResearchDataset
from hdw_market_data.assets import ASSET_REGISTRY
from hdw_market_data.analytics import calculate,normalize_currency,rolling_rankings,keltner_evidence,CALCULATION_VERSION

EXAMPLE=Path(__file__).resolve().parents[1]/'examples/comparative_workflow.py'


@pytest.fixture
def inputs():
    return runpy.run_path(str(EXAMPLE))['build_example']('crypto')


@pytest.mark.parametrize('kind',['crypto','equity'])
def test_installed_public_comparison_and_core_only_examples(kind):
    u,d,b=runpy.run_path(str(EXAMPLE))['build_example'](kind);r=calculate(u,d,b)
    assert ASSET_REGISTRY=={}
    assert r['calculation_version']==CALCULATION_VERSION=='session-comparisons-v2-metric-windows'
    assert r['breadth']['eligible']==2
    assert len(r['ranking'])==2 and all(r['metrics'][s]['rank'] is not None for s in r['ranking'])
    assert r['metrics']['REFERENCE']['relative_pp']['5']==0
    closes=d.histories['EXAMPLE_A'].frame.close.groupby(b.session).last()
    expected=100*(closes.iloc[-1]/closes.iloc[-6]-1)
    assert r['metrics']['EXAMPLE_A']['returns_pct']['5']==expected
    assert r['metrics']['EXAMPLE_A']['keltner_reentry'] is None
    assert r['metric_eligibility']['EXAMPLE_A']['keltner_reentry']['exclusion_reason']=='Supporting technical evidence not supplied'
    assert r['implementation_identity']['version']=='0.2.0'


def test_metric_windows_and_explicit_benchmark_coverage(inputs):
    u,d,b=inputs;histories=dict(d.histories);original=histories['REFERENCE']
    frame=original.frame.drop(original.frame.index[-24*30]);histories['REFERENCE']=CandleSeries('REFERENCE',original.market,original.provider,'1h',frame,d.as_of_utc)
    gapped=ResearchDataset(d.as_of_utc,histories,{**d.statuses,'REFERENCE':DataSourceStatus(original.provider,'GAPPED','1h')},d.metadata)
    r=calculate(u,gapped,b)
    assert r['breadth']['eligible']==2 and r['quality']['REFERENCE']['status']=='GAPPED'
    assert r['metric_eligibility']['EXAMPLE_A']['relative_pp']['5']['status']=='ELIGIBLE'
    assert r['metric_eligibility']['EXAMPLE_A']['relative_pp']['60']['status']=='UNAVAILABLE'
    assert r['metrics']['EXAMPLE_A']['recovery_fraction'] is not None
    assert r['metrics']['REFERENCE']['recovery_fraction'] is None


def test_direct_conversion_preserves_native_and_requires_exact_rates(inputs):
    u,d,b=inputs;u=deepcopy(u);u['analytical_currency']='TARGET'
    fx={'symbol':'RATE','provider':'binance','market':'USDTARGET','from_currency':'USD','metadata':{'asset_class':'crypto','calendar':'24/7-UTC','quote_currency':'TARGET','base_asset':'USD','price_basis':'raw'}}
    u['conversions']=[fx];rate=d.histories['REFERENCE'].frame.copy()
    values=np.linspace(.9,1.1,len(rate))
    for col in ['open','high','low','close']:rate[col]=values
    rate=rate.iloc[:-1]
    raw=ResearchDataset(d.as_of_utc,{**d.histories,'RATE':CandleSeries('RATE',fx['market'],'binance','1h',rate,d.as_of_utc)},
      {**d.statuses,'RATE':DataSourceStatus('binance','STALE','1h')},{**d.metadata,'RATE':fx['metadata']})
    converted=normalize_currency(u,raw)
    pd.testing.assert_series_equal(converted.histories['EXAMPLE_A'].frame.close,d.histories['EXAMPLE_A'].frame.close)
    assert pd.isna(converted.histories['EXAMPLE_A'].frame.analytical_close.iloc[-1])
    assert 'analytical_close' not in raw.histories['EXAMPLE_A'].frame
    assert calculate(u,converted,b)['ranking']==[]


def test_causal_rolling_settings_and_cohort_transitions(inputs):
    u,d,b=inputs;r=rolling_rankings(u,d,b,period=35)
    assert r['origin']=='RECONSTRUCTED' and r['persistent_observations_created']==0
    assert len(r['rows'])==5
    daily=rolling_rankings(u,d,b,period=10,sampling='daily',relative=False,horizon=1)
    assert len(daily['rows'])==10 and r['identity']!=daily['identity']
    assert all(v is None for v in r['rows'][0]['rank_changes'].values())
    assert all(row['cohort_note']=='Comparable to preceding sample' for row in r['rows'][1:])


def test_source_integrity_disqualifies_without_repair(inputs):
    u,d,b=inputs;histories=dict(d.histories);series=histories['EXAMPLE_A'];frame=series.frame
    frame.iloc[-1,frame.columns.get_loc('high')]=0
    histories['EXAMPLE_A']=CandleSeries(series.asset,series.market,series.provider,'1h',frame,d.as_of_utc)
    r=calculate(u,ResearchDataset(d.as_of_utc,histories,d.statuses,d.metadata),b)
    assert r['quality']['EXAMPLE_A']['status']=='INVALID_DATA'
    assert r['metrics']['EXAMPLE_A']['rank'] is None
    assert r['metrics']['EXAMPLE_A']['returns_pct']['1'] is None


def test_optional_ta_path_is_explicit(inputs):
    pytest.importorskip('hdw_ta')
    u,d,b=inputs;evidence=keltner_evidence(u,d,b);r=calculate(u,d,b,supporting_evidence=evidence)
    assert all(type(r['metrics'][s]['keltner_reentry']) is bool for s in r['metrics'])
    assert r['implementation_identity']['supporting_evidence']['package']=='hdw-ta'


def test_later_evidence_and_changed_implementation_do_not_join_chain(inputs):
    u,d,b=inputs;r=calculate(u,d,b)
    prior={'id':'future','recorded_at_utc':'2026-12-19T00:00:00Z','cutoff_utc':'2027-01-01T00:00:00Z','comparison_key':r['comparison_key'],'analytics':r}
    assert calculate(u,d,b,[prior])['comparable_prior_observations']==0
    different=calculate(u,d,b,implementation_context={'consumer':'another implementation'})
    assert different['semantic_comparison_key']==r['semantic_comparison_key']
    assert different['comparison_key']!=r['comparison_key']
