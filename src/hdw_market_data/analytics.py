"""Pure session-aware comparisons; no acquisition or persistence."""
import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from dataclasses import asdict
from datetime import datetime
import importlib.metadata
import json
from .models import CandleSeries, DataSourceStatus, ResearchDataset, utc_timestamp
from .validation import validate_candle_grid

__all__ = ['CALCULATION_VERSION', 'calculate', 'session_context', 'rolling_rankings',
           'normalize_currency', 'keltner_evidence', 'implementation_identity']

CALCULATION_VERSION = 'session-comparisons-v2-metric-windows'


def session_context(universe, dataset, bars, cutoff=None):
    if set(dataset.histories) != {v['symbol'] for v in universe['instruments']}:
        raise ValueError('Dataset membership must exactly match the observation universe')
    frames,statuses=_validated_inputs(universe,dataset,bars)
    cutoff=dataset.as_of_utc if cutoff is None else utc_timestamp(cutoff)
    if cutoff>dataset.as_of_utc:raise ValueError('Session cutoff cannot exceed dataset cutoff')
    closes=bars.groupby('session',sort=True).close_utc.max()
    sessions=list(closes.index[closes<=cutoff])
    if not sessions:raise ValueError('No fully closed session exists at this cutoff')
    daily,native,quality={},{},{}
    for symbol,series in dataset.histories.items():
        values=[];analytical=[];missing=[]
        for session in sessions:
            expected=bars.index[bars.session==session]
            window=frames[symbol].reindex(expected)
            complete=bool(len(window) and window[['open','high','low','close']].notna().all().all())
            values.append([window.open.iloc[0],window.high.max(),window.low.min(),window.close.iloc[-1]] if complete else [np.nan]*4)
            close=window.get('analytical_close',window.close).iloc[-1] if complete else np.nan
            analytical.append(close)
            if not complete or pd.isna(close):missing.append(session)
        native[symbol]=pd.DataFrame(values,index=sessions,columns=['open','high','low','close'])
        daily[symbol]=pd.Series(analytical,index=sessions,dtype=float)
        status=statuses[symbol]
        quality[symbol]={'status':status.status,'stale':status.stale,'error':status.error,
          'missing_sessions':missing,'completed_sessions':len(sessions)-len(missing)}
        if missing and quality[symbol]['status']=='OK':quality[symbol]['status']='GAPPED'
        conversion=dataset.metadata.get(symbol,{}).get('conversion')
        if conversion:quality[symbol]['conversion']=conversion
    return pd.DataFrame(daily),native,quality,sessions,closes


def window_eligibility(values, expected, quality, *, minimum=None):
    """Evidence for precisely the observations consumed; never fills gaps."""
    available=int(values.notna().sum())
    fatal=quality.get('status') in ['ERROR','MISSING','INVALID_DATA']
    needed=expected if minimum is None else minimum
    eligible=not fatal and available>=needed and (minimum is not None or len(values)==expected)
    reason=None
    if fatal:reason=quality.get('error') or 'Fundamental input integrity failure'
    elif not eligible:
        reason='Insufficient lookback' if len(values)<expected and minimum is None else 'Missing required historical observations'
        if quality.get('conversion') and quality['conversion']['missing_aligned_rates']:
            reason='Currency conversion unavailable in required window'
    return {'window_start':str(values.index[0]) if len(values) else None,
      'window_end':str(values.index[-1]) if len(values) else None,'expected_observations':expected,
      'available_observations':available,'minimum_observations':needed,
      'status':'ELIGIBLE' if eligible else 'UNAVAILABLE','exclusion_reason':reason,
      'partial_coverage':available<expected}


def paired_eligibility(own, benchmark):
    result=dict(own)
    result['expected_observations']+=benchmark['expected_observations']
    result['available_observations']+=benchmark['available_observations']
    result['minimum_observations']+=benchmark['minimum_observations']
    result['partial_coverage']=own['partial_coverage'] or benchmark['partial_coverage']
    if benchmark['status']!='ELIGIBLE':
        result.update(status='UNAVAILABLE',exclusion_reason='Benchmark unavailable: '+str(benchmark['exclusion_reason']))
    return result


def calculate(universe,dataset,bars,previous=None,*,supporting_evidence=None,implementation_context=None):
    prices,native,quality,sessions,completed=session_context(universe,dataset,bars)
    benchmark=universe.get('benchmark');horizons=universe['horizons'];primary=str(universe['primary_horizon'])
    metrics={};eligibility={}
    for symbol in prices:
        eligibility[symbol]={'returns_pct':{}}
        returns={}
        for h in horizons:
            window=prices[symbol].iloc[-h-1:]
            evidence=window_eligibility(window,h+1,quality[symbol])
            eligibility[symbol]['returns_pct'][str(h)]=evidence
            returns[str(h)]=float((window.iloc[-1]/window.iloc[0]-1)*100) if evidence['status']=='ELIGIBLE' else None
        metrics[symbol]={'returns_pct':returns}
    for symbol in prices:
        close=prices[symbol];frame=native[symbol];e=eligibility[symbol]
        e['relative_pp']={str(h):paired_eligibility(e['returns_pct'][str(h)],eligibility[benchmark]['returns_pct'][str(h)]) if benchmark else dict(e['returns_pct'][str(h)]) for h in horizons}
        relative={str(h):metrics[symbol]['returns_pct'][str(h)]-(metrics[benchmark]['returns_pct'][str(h)] if benchmark else 0) if e['relative_pp'][str(h)]['status']=='ELIGIBLE' else None for h in horizons}
        e['ranking']=dict(e['relative_pp'][primary]);e['breadth']=dict(e['ranking'])
        short,long=str(horizons[0]),str(horizons[-1])
        e['relative_momentum']=paired_eligibility(e['relative_pp'][short],e['relative_pp'][long])
        if short==long:e['relative_momentum'].update(status='UNAVAILABLE',exclusion_reason='Two distinct horizons required')
        momentum=relative[short]/horizons[0]-relative[long]/horizons[-1] if e['relative_momentum']['status']=='ELIGIBLE' else None
        full=window_eligibility(close,len(sessions),quality[symbol])
        for name in ['drawdown','max_drawdown','recovery_fraction']:e[name]=dict(full)
        dd=(close/close.cummax()-1)*100 if full['status']=='ELIGIBLE' else close*np.nan
        recovery=None
        if full['status']=='ELIGIBLE' and (dd<0).any():
            trough=dd.idxmin();peak=close.cummax().loc[trough];low=close.loc[trough]
            recovery=float(np.clip((close.iloc[-1]-low)/(peak-low),0,1))
        elif full['status']=='ELIGIBLE':e['recovery_fraction'].update(status='UNAVAILABLE',exclusion_reason='No drawdown in required window')
        # Recursive Keltner/EMA state consumes all loaded native session OHLC.
        native_valid=frame.notna().all(axis=1)
        supporting_window=frame.close.where(native_valid)
        technical=window_eligibility(supporting_window,max(20,len(sessions)),quality[symbol])
        e['keltner_reentry']=technical;supporting=None
        if technical['status']=='ELIGIBLE':
            value=(supporting_evidence or {}).get('values',{}).get(symbol)
            if value is None:
                technical.update(status='UNAVAILABLE',exclusion_reason='Supporting technical evidence not supplied')
            elif type(value) is not bool:
                raise ValueError('Supporting Keltner evidence must be bool or None')
            else:supporting=value
        metrics[symbol].update(relative_pp=relative,eligible=e['ranking']['status']=='ELIGIBLE',
          relative_momentum_pp_per_session=momentum,drawdown_pct=float(dd.iloc[-1]) if pd.notna(dd.iloc[-1]) else None,
          max_drawdown_pct=float(dd.min()) if dd.notna().any() else None,recovery_fraction=recovery,
          keltner_reentry=supporting,technical_currency=dataset.metadata.get(symbol,{}).get('quote_currency'),
          rank=None,rank_change=None,previous_top_quartile_fraction=None)
    targets=[s for s in metrics if s!=benchmark]
    eligible=[s for s in targets if metrics[s]['eligible']]
    ordered=sorted(eligible,key=lambda s:(-metrics[s]['relative_pp'][primary],s))
    for rank,symbol in enumerate(ordered,1):metrics[symbol]['rank']=rank
    cohort={k:v for k,v in universe.items() if k not in ['name','offline_cutoff_utc','schedule']}
    for key in ['instruments','conversions']:
        if key in cohort:cohort[key]=[{k:v for k,v in s.items() if k!='csv'} for s in universe[key]]
    cohort['calculation_version']=CALCULATION_VERSION
    cohort['eligible']=eligible
    semantic_key=digest(cohort)
    implementation=implementation_identity(evidence=(supporting_evidence or {}).get('identity'),context=implementation_context)
    comparison_key=digest({'semantics':semantic_key,'implementation':implementation})
    compatible=[r for r in previous or [] if r['comparison_key']==comparison_key and pd.Timestamp(r['cutoff_utc'])<dataset.as_of_utc]
    compatible.sort(key=lambda r:(r['cutoff_utc'],r['recorded_at_utc'],r['id']),reverse=True)
    unique={}
    for r in compatible:unique.setdefault(r['cutoff_utc'],r)
    compatible=list(unique.values())[:5]
    for s in ordered:
        if compatible:
            metrics[s]['rank_change']=compatible[0]['analytics']['metrics'][s]['rank']-metrics[s]['rank']
            metrics[s]['previous_top_quartile_fraction']=sum(r['analytics']['metrics'][s]['rank']<=max(1,int(np.ceil(len(ordered)/4))) for r in compatible)/len(compatible)
    available=prices.columns[prices.notna().any()]
    anchors=prices[list(available)].dropna().index if len(available) else []
    anchor=anchors[0] if len(anchors) else None
    indexed=prices/prices.loc[anchor]*100 if anchor is not None else prices*np.nan
    if anchor is not None:indexed.loc[indexed.index<anchor]=np.nan
    relative_curves=indexed.div(indexed[benchmark],axis=0)*100 if benchmark else indexed
    daily_returns=prices.pct_change(fill_method=None)
    cw=universe.get('correlation_window',20);correlations={};corr_evidence={};divergence={}
    for symbol in prices:
        correlations[symbol]={};corr_evidence[symbol]={}
        for other in prices:
            pair=daily_returns[[symbol,other]].iloc[-cw:]
            valid=pair.notna().all(axis=1)
            observed=pd.Series(np.where(valid,1.,np.nan),index=pair.index)
            q=quality[symbol] if quality[symbol]['status'] in ['ERROR','MISSING','INVALID_DATA'] else quality[other]
            evidence=window_eligibility(observed,cw,q,minimum=5)
            value=pair.iloc[:,0].corr(pair.iloc[:,1],min_periods=5) if evidence['status']=='ELIGIBLE' else np.nan
            if pd.isna(value) and evidence['status']=='ELIGIBLE':evidence.update(status='UNAVAILABLE',exclusion_reason='Correlation undefined for constant paired returns')
            correlations[symbol][other]=value;corr_evidence[symbol][other]=evidence
        eligibility[symbol]['correlations']=corr_evidence[symbol]
        if benchmark and symbol!=benchmark:
            old=daily_returns[[symbol,benchmark]].iloc[-2*cw:-cw]
            valid=old.notna().all(axis=1)
            observed=pd.Series(np.where(valid,1.,np.nan),index=old.index)
            q=quality[symbol] if quality[symbol]['status'] in ['ERROR','MISSING','INVALID_DATA'] else quality[benchmark]
            evidence=window_eligibility(observed,cw,q,minimum=5)
            old_corr=old.iloc[:,0].corr(old.iloc[:,1],min_periods=5) if evidence['status']=='ELIGIBLE' else np.nan
            if pd.isna(old_corr) and evidence['status']=='ELIGIBLE':evidence.update(status='UNAVAILABLE',exclusion_reason='Correlation undefined for constant paired returns')
            eligibility[symbol]['previous_correlation']=evidence
            recent=correlations[symbol][benchmark]
            eligibility[symbol]['correlation_change']=paired_eligibility(corr_evidence[symbol][benchmark],evidence)
            divergence[symbol]={'recent_correlation':recent,'previous_correlation':old_corr,
              'correlation_change':recent-old_corr if pd.notna(recent) and pd.notna(old_corr) else None,
              'recent_pairs':corr_evidence[symbol][benchmark]['available_observations'],'previous_pairs':int(valid.sum()),'window_sessions':cw}
    for symbol in prices:
        if benchmark:
            eligibility[symbol]['relative_recovery']=paired_eligibility(eligibility[symbol]['recovery_fraction'],eligibility[benchmark]['recovery_fraction'])
        metrics[symbol]['relative_recovery_pp']=(metrics[symbol]['recovery_fraction']-metrics[benchmark]['recovery_fraction'])*100 if benchmark and eligibility[symbol]['relative_recovery']['status']=='ELIGIBLE' else None
    positive=sum(metrics[s]['returns_pct'][primary]>0 for s in eligible)
    outperform=sum(metrics[s]['relative_pp'][primary]>0 for s in eligible)
    portfolio=None
    if universe.get('weights') is not None:
        active={s:w for s,w in universe['weights'].items() if w>0}
        portfolio=indexed[list(active)].mul(pd.Series(active)).sum(axis=1,min_count=len(active)).tolist()
    return plain({'calculation_version':CALCULATION_VERSION,'effective_session':sessions[-1],'index_base_session':anchor,
      'sessions':sessions,'session_closes_utc':[completed[s].isoformat() for s in sessions],
      'comparison_key':comparison_key,'semantic_comparison_key':semantic_key,'implementation_identity':implementation,'comparable_prior_observations':len(compatible),
      'memory_status':'COMPARABLE' if compatible else 'NO_COMPARABLE_PRIOR_OBSERVATION',
      'metrics':metrics,'metric_eligibility':eligibility,'quality':quality,'ranking':ordered,
      'breadth':{'configured':len(targets),'eligible':len(eligible),'positive':positive,'outperforming':outperform,
        'coverage':len(eligible)/len(targets),'positive_fraction_of_eligible':positive/len(eligible) if eligible else None},
      'breadth_status':'ELIGIBLE' if eligible else 'UNAVAILABLE','correlation_window':cw,
      'indexed':indexed.to_dict('list'),'relative_indexed':relative_curves.to_dict('list'),
      'correlations':correlations,'divergence':divergence,
      'drawdowns':{s:((prices[s]/prices[s].cummax()-1)*100).tolist() if eligibility[s]['drawdown']['status']=='ELIGIBLE' else [None]*len(sessions) for s in prices},
      'portfolio_index':portfolio})


def rolling_rankings(universe,dataset,bars,*,horizon=None,period=60,sampling='weekly',symbols=None,benchmark=None,relative=True,implementation_context=None):
    """Ephemeral causal reconstructions from retained prices; no memory writes."""
    horizon=universe['primary_horizon'] if horizon is None else horizon
    if type(horizon) is not int or not 1<=horizon<=365:raise ValueError('Ranking horizon must be 1–365 sessions')
    if type(period) is not int or not 1<=period<=365:raise ValueError('Historical period must be 1–365 sessions')
    if sampling not in ['daily','weekly']:raise ValueError('Sampling must be daily or weekly')
    prices,_,quality,sessions,closes=session_context(universe,dataset,bars)
    benchmark=universe.get('benchmark') if benchmark is None else benchmark
    if benchmark is not None and benchmark not in prices:raise ValueError('Benchmark must be a configured member')
    selected=list(prices.columns if symbols is None else symbols)
    if set(selected)-set(prices):raise ValueError('Unknown selected constituent')
    targets=[s for s in selected if s!=benchmark]
    candidates=sessions[-period:]
    if sampling=='weekly':
        # Seven-calendar-day weeks ending on the latest completed session weekday.
        # Crypto therefore reproduces Friday-to-Friday commissioning snapshots.
        by_week={}
        ending=pd.Timestamp(sessions[-1]).strftime('%a').upper()
        for s in candidates:by_week[str(pd.Timestamp(s).to_period('W-'+ending))]=s
        candidates=list(by_week.values())
    rows=[];prior=None
    for session in candidates:
        end=sessions.index(session)+1
        evidence={};values={}
        for symbol in targets:
            a=prices[symbol].iloc[max(0,end-horizon-1):end]
            e=window_eligibility(a,horizon+1,quality[symbol])
            if relative and benchmark:
                b=prices[benchmark].iloc[max(0,end-horizon-1):end]
                e=paired_eligibility(e,window_eligibility(b,horizon+1,quality[benchmark]))
            evidence[symbol]=e
            if e['status']=='ELIGIBLE':
                values[symbol]=float((a.iloc[-1]/a.iloc[0]-1)*100)
                if relative and benchmark:values[symbol]-=float((b.iloc[-1]/b.iloc[0]-1)*100)
        order=sorted(values,key=lambda s:(-values[s],s));ranks={s:order.index(s)+1 if s in order else None for s in targets}
        cohort=sorted(order);comparable=prior is not None and prior['eligible_cohort']==cohort
        row={'session':session,'cutoff_utc':closes[session].isoformat(),'eligible_cohort':cohort,
          'ranking':order,'ranks':ranks,'relative_pp' if relative else 'returns_pct':values,'eligibility':evidence,
          'rank_changes':{s:prior['ranks'][s]-ranks[s] if comparable and ranks[s] is not None else None for s in targets},
          'cohort_note':'Comparable to preceding sample' if comparable else 'First sample or eligible cohort changed; rank changes unavailable'}
        rows.append(row);prior=row
    implementation=implementation_identity(context=implementation_context)
    semantic_settings={'calculation_version':CALCULATION_VERSION,'universe':universe,'horizon':horizon,'period':period,'sampling':sampling,'symbols':selected,'benchmark':benchmark,'relative':relative}
    identity=digest({'semantic_settings':semantic_settings,'implementation_identity':implementation,
      'retained_price_identity':digest({'sessions':sessions,'prices':prices.to_dict('list'),'quality':quality,'cutoff':dataset.as_of_utc})})
    return plain({'origin':'RECONSTRUCTED','persistent_observations_created':0,'calculation_version':CALCULATION_VERSION,
      'identity':identity,'implementation_identity':implementation,'horizon':horizon,'period_sessions':period,'sampling':sampling,'benchmark':benchmark,'relative':relative,
      'rows':rows,'persistence':{s:{'eligible_samples':sum(r['ranks'][s] is not None for r in rows),
        'first_place_samples':sum(r['ranks'][s]==1 for r in rows)} for s in targets}})



def plain(value):
    """Internal JSON projection; nonfinite results stay missing, never zero."""
    if isinstance(value,dict) or hasattr(value,'items'):return {str(k):plain(v) for k,v in value.items()}
    if isinstance(value,(list,tuple,set,frozenset)):return [plain(v) for v in value]
    if isinstance(value,(pd.Timestamp,datetime)):return value.isoformat()
    if isinstance(value,np.generic):return plain(value.item())
    if isinstance(value,float) and not np.isfinite(value):return None
    return value


def digest(value):
    return hashlib.sha256(json.dumps(plain(value),sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def implementation_identity(*,evidence=None,context=None):
    """Implementation/artifact provenance, separate from semantic policy version."""
    distribution=importlib.metadata.distribution('hdw-market-data')
    direct=distribution.read_text('direct_url.json')
    artifact=json.loads(direct).get('archive_info',{}).get('hashes',{}) if direct else {}
    return {'package':'hdw-market-data','version':distribution.version,
      'analytics_source_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
      'validation_source_sha256':hashlib.sha256(Path(__file__).with_name('validation.py').read_bytes()).hexdigest(),
      'artifact_hashes':artifact,'supporting_evidence':plain(evidence),'caller_context':plain(context)}


def _validated_inputs(universe,dataset,bars):
    """Reuse canonical validation; retain supplied source statuses and missing rows."""
    entries=universe.get('instruments',[])
    keys=[v['symbol'] for v in entries]
    if not 2<=len(keys)<=50 or len(set(keys))!=len(keys):raise ValueError('Configure 2–50 unique instrument identities; no default universe')
    if set(dataset.histories)!=set(keys) or set(dataset.statuses)!=set(keys):
        raise ValueError('Dataset membership and temporal statuses must exactly match the comparison universe')
    horizons=universe.get('horizons',[])
    if not horizons or horizons!=sorted(set(horizons)) or any(type(h) is not int or not 1<=h<=365 for h in horizons):
        raise ValueError('Horizons must be ordered unique session counts, 1–365')
    if universe.get('primary_horizon') not in horizons:raise ValueError('Primary horizon must be configured')
    if universe.get('benchmark') is not None and universe['benchmark'] not in keys:raise ValueError('Benchmark must be a configured member')
    cw=universe.get('correlation_window',20)
    if type(cw) is not int or not 5<=cw<=365:raise ValueError('Correlation window must be 5–365 sessions')
    weights=universe.get('weights')
    if weights is not None and (set(weights)!=set(keys) or any(type(w) not in [int,float] or not np.isfinite(w) or w<0 for w in weights.values()) or not np.isclose(sum(weights.values()),1)):
        raise ValueError('Weights must cover every member, be nonnegative and sum to one')
    if not isinstance(bars,pd.DataFrame) or not isinstance(bars.index,pd.DatetimeIndex) or bars.index.tz is None or bars.index.hasnans or not bars.index.is_unique or not bars.index.is_monotonic_increasing or not {'close_utc','session'}<=set(bars):
        raise ValueError('Schedule requires unique ordered aware opens, close_utc and session')
    closes=pd.DatetimeIndex(bars.close_utc)
    if closes.tz is None or closes.hasnans or not closes.is_monotonic_increasing or (closes<=bars.index).any() or (closes>bars.index+pd.Timedelta(hours=1)).any():
        raise ValueError('Schedule bounds must include actual shortened final hourly bars')
    if bars.empty:raise ValueError('No scheduled observations')
    labels=bars.session.astype(str)
    if list(labels)!=sorted(labels):raise ValueError('Session groups must be chronologically ordered')
    groups={(v['metadata']['asset_class'],v['metadata']['calendar'],v['metadata']['price_basis']) for v in entries}
    if len(groups)!=1:raise ValueError('Comparisons require compatible asset class, calendar and price basis')
    kind,calendar,basis=next(iter(groups))
    if kind not in ['crypto','equity']:raise ValueError('Supported classes are crypto and equity')
    if kind=='crypto':
        if calendar!='24/7-UTC' or basis!='raw':raise ValueError('Crypto requires UTC sessions and raw prices')
        for label in labels.unique():
            start=utc_timestamp(str(label)+'T00:00:00Z')
            expected=pd.date_range(start,start+pd.Timedelta(days=1),freq='h',inclusive='left')
            group=bars.loc[labels==label]
            if not group.index.equals(expected) or not (group.close_utc==group.index+pd.Timedelta(hours=1)).all():
                raise ValueError('Crypto schedule requires all 24 hourly bars in each UTC day')
    schedule=None
    if kind=='equity':
        definition=universe.get('schedule',{})
        schedule={**definition,'calendar':calendar,'interval':'1h','bars':bars}
        if not definition.get('source') or not {'coverage_start_utc','coverage_end_utc'}<=set(definition):
            raise ValueError('Equity schedule requires explicit provenance and coverage')
    target=universe.get('analytical_currency',entries[0]['metadata']['quote_currency'])
    frames={};statuses={}
    for entry in entries:
        symbol=entry['symbol'];series=dataset.histories[symbol];metadata=dataset.metadata.get(symbol,{})
        for field in ['asset_class','calendar','price_basis','quote_currency']:
            if metadata.get(field)!=entry['metadata'].get(field):raise ValueError(f'{symbol}: incompatible or unknown {field}')
        if series.asset!=symbol or series.market!=entry['market'] or series.provider!=entry['provider'] or series.interval!='1h':
            raise ValueError(f'{symbol}: series identity must match the configured instrument')
        frame=series.frame;status=dataset.statuses[symbol]
        index=frame.index
        if not isinstance(index,pd.DatetimeIndex) or index.tz is None or index.hasnans or not index.is_unique or not index.is_monotonic_increasing:
            status=DataSourceStatus(entry['provider'],'INVALID_DATA','1h',error='Input timestamps must be aware, ordered and unique')
        elif status.status not in ['ERROR','MISSING','INVALID_DATA']:
            # Retained later observations are not earlier evidence. Validate the
            # explicitly requested completed window without using later prices.
            completed=bars.index[bars.close_utc<=dataset.as_of_utc]
            frame=frame.loc[(index>=bars.index[0]) & (index<=completed[-1])] if len(completed) else frame.iloc[:0]
        if entry['metadata']['quote_currency']!=target and (metadata.get('analytical_currency')!=target or not metadata.get('conversion') or 'analytical_close' not in frame):
            raise ValueError(f'{symbol}: explicit aligned currency normalization is required')
        if 'analytical_close' in frame and not metadata.get('conversion'):
            raise ValueError(f'{symbol}: undeclared converted close column')
        if status.status not in ['ERROR','MISSING','INVALID_DATA']:
            checked=validate_candle_grid(frame,interval='1h',as_of=dataset.as_of_utc,provider=entry['provider'],
              market_metadata={**entry['metadata'],'timestamp_meaning':'bar_open'},expected_schedule=schedule)
            prices=frame[['open','high','low','close']].apply(pd.to_numeric,errors='coerce') if set(['open','high','low','close'])<=set(frame) else pd.DataFrame()
            converted=pd.to_numeric(frame.analytical_close,errors='coerce').dropna() if 'analytical_close' in frame else pd.Series(dtype=float)
            bad_converted=len(converted) and (not np.isfinite(converted.to_numpy()).all() or not (converted>0).all())
            if checked.status=='INVALID_DATA' or (not frame.empty and (prices.empty or not (prices>0).all().all())) or bad_converted:
                status=DataSourceStatus(entry['provider'],'INVALID_DATA','1h',error=checked.error or 'Fundamental input integrity failure')
        if status.status in ['ERROR','MISSING','INVALID_DATA']:
            frame=pd.DataFrame(columns=['open','high','low','close','volume'],index=pd.DatetimeIndex([],tz='UTC'))
        frames[symbol]=frame;statuses[symbol]=status
    return frames,statuses


def normalize_currency(universe,dataset):
    """Explicit direct hourly-close conversion; returns member-only defensive data.

    Supply native members and configured conversion series in dataset. Source
    frames remain unchanged. No rates, providers or calendars are acquired.
    """
    entries=universe['instruments']
    if not 2<=len(entries)<=50:raise ValueError('Configure 2–50 comparison members')
    target=universe.get('analytical_currency',entries[0]['metadata']['quote_currency'])
    histories={};statuses={};metadata={}
    for entry in entries:
        symbol=entry['symbol'];native=dataset.histories[symbol];currency=entry['metadata']['quote_currency']
        frame=native.frame;meta=plain(dataset.metadata[symbol]);meta['analytical_currency']=target
        if currency!=target:
            matches=[v for v in universe.get('conversions',[]) if v.get('from_currency')==currency and v['metadata'].get('base_asset')==currency and v['metadata'].get('quote_currency')==target]
            if len(matches)!=1:raise ValueError(f'Currency conversion unavailable: configure one explicit {currency}/{target} series')
            conversion=matches[0];fx=conversion['symbol'];series=dataset.histories.get(fx)
            fx_status=dataset.statuses.get(fx,DataSourceStatus(conversion['provider'],'MISSING','1h',error='Conversion series unavailable'))
            if series is None:rate=pd.DataFrame(columns=['close'],index=pd.DatetimeIndex([],tz='UTC'))
            else:
                rate=series.frame;fm=dataset.metadata.get(fx,{})
                if series.market!=conversion['market'] or series.provider!=conversion['provider'] or fm.get('base_asset')!=currency or fm.get('quote_currency')!=target:
                    raise ValueError('Conversion identity, direction or currency contradicts explicit configuration')
                if fx_status.status not in ['ERROR','MISSING','INVALID_DATA']:
                    checked=validate_candle_grid(rate,interval='1h',as_of=dataset.as_of_utc,provider=conversion['provider'],market_metadata={'asset_class':'crypto'})
                    if checked.status=='INVALID_DATA':fx_status=checked
            aligned=rate.close.reindex(frame.index)
            if fx_status.status in ['ERROR','MISSING','INVALID_DATA']:aligned[:]=np.nan
            frame['analytical_close']=frame.close*aligned
            meta['conversion']={'series':fx,'from_currency':currency,'to_currency':target,
              'method':'native close × same hourly-open conversion close; no converted OHLC',
              'missing_aligned_rates':int(aligned.isna().sum()),'status':plain(asdict(fx_status)),'technical_currency':currency}
        histories[symbol]=CandleSeries(symbol,native.market,native.provider,'1h',frame,dataset.as_of_utc)
        statuses[symbol]=dataset.statuses[symbol];metadata[symbol]=meta
    return ResearchDataset(dataset.as_of_utc,histories,statuses,metadata)


def keltner_evidence(universe,dataset,bars):
    """Optional hdw_ta integration; never imported by core comparisons."""
    try:
        from hdw_ta import keltner_channels,keltner_reentry_events
        import hdw_ta.keltner
    except ImportError as exc:
        raise ImportError('Keltner evidence requires separately installed hdw_ta; core analytics do not') from exc
    _,native,quality,sessions,_=session_context(universe,dataset,bars)
    values={}
    for symbol,frame in native.items():
        evidence=window_eligibility(frame.close.where(frame.notna().all(axis=1)),max(20,len(sessions)),quality[symbol])
        value=None
        if evidence['status']=='ELIGIBLE':
            f=frame.copy();f.index=pd.to_datetime(f.index,utc=True)
            kc=keltner_channels(f.high,f.low,f.close)
            value=bool(keltner_reentry_events(f.close,kc.kc_upper,kc.kc_lower).kc_entry.iloc[-1])
        values[symbol]=value
    return {'values':values,'identity':{'package':'hdw-ta','version':importlib.metadata.version('hdw-ta'),
      'source_sha256':hashlib.sha256(Path(hdw_ta.keltner.__file__).read_bytes()).hexdigest()}}
