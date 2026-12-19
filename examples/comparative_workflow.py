"""Offline synthetic crypto/equity comparison using only declared core packages."""
import argparse
import json
import numpy as np
import pandas as pd
from hdw_market_data import CandleSeries,DataSourceStatus,ResearchDataset
from hdw_market_data.analytics import calculate


def build_example(kind='crypto'):
    days=pd.date_range('2026-01-05',periods=90,freq='D' if kind=='crypto' else 'B')
    rows=[]
    for day in days:
        opening=day.tz_localize('UTC') if kind=='crypto' else (day+pd.Timedelta(hours=9,minutes=30)).tz_localize('America/New_York').tz_convert('UTC')
        closing=opening+pd.Timedelta(hours=24 if kind=='crypto' else 6,minutes=0 if kind=='crypto' else 30)
        for stamp in pd.date_range(opening,closing,freq='h',inclusive='left'):
            rows.append({'open_utc':stamp,'close_utc':min(stamp+pd.Timedelta(hours=1),closing),'session':str(day.date())})
    bars=pd.DataFrame(rows).set_index('open_utc');cutoff=bars.close_utc.max()
    calendar='24/7-UTC' if kind=='crypto' else 'SYNTHETIC_WEEKDAY_SESSIONS'
    instruments=[];histories={};statuses={};metadata={}
    for number,symbol in enumerate(['EXAMPLE_A','EXAMPLE_B','REFERENCE']):
        meta={'asset_class':kind,'calendar':calendar,'quote_currency':'USD','price_basis':'raw'}
        provider='binance' if kind=='crypto' else 'yahoo';market=symbol+'USD' if kind=='crypto' else symbol
        instruments.append({'symbol':symbol,'provider':provider,'market':market,'metadata':meta})
        t=np.arange(len(bars),dtype=float)/len(bars)
        close=(10+number)*np.exp((.12-.025*number)*t+.02*np.sin(10*t+number))
        frame=pd.DataFrame({'open':close*.999,'high':close*1.01,'low':close*.99,'close':close,'volume':1000.},index=bars.index)
        histories[symbol]=CandleSeries(symbol,market,provider,'1h',frame,cutoff)
        statuses[symbol]=DataSourceStatus(provider,'OK','1h');metadata[symbol]=meta
    universe={'id':'synthetic-'+kind,'name':'Synthetic '+kind,'instruments':instruments,'benchmark':'REFERENCE',
      'horizons':[1,5,20,60],'primary_horizon':5,'correlation_window':20}
    if kind=='equity':universe['schedule']={'source':'SYNTHETIC_EXAMPLE_NOT_AN_EXCHANGE_CALENDAR',
      'coverage_start_utc':bars.index[0].normalize().isoformat(),'coverage_end_utc':cutoff.ceil('D').isoformat()}
    return universe,ResearchDataset(cutoff,histories,statuses,metadata),bars


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--kind',choices=['crypto','equity'],default='crypto');args=parser.parse_args()
    u,d,b=build_example(args.kind);result=calculate(u,d,b)
    print(json.dumps({'synthetic':True,'ranking':result['ranking'],'breadth':result['breadth'],
      'calculation_version':result['calculation_version'],'technical_evidence':'not supplied; no hdw_ta needed'},indent=2))
