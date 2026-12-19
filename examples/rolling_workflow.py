"""Read-only causal ranks from the synthetic example; no observations are stored."""
from pathlib import Path
import json
import runpy
from hdw_market_data.analytics import rolling_rankings

build=runpy.run_path(str(Path(__file__).with_name('comparative_workflow.py')))['build_example']
universe,dataset,bars=build('crypto')
result=rolling_rankings(universe,dataset,bars,horizon=5,period=35,sampling='weekly')
print(json.dumps({'origin':result['origin'],'persistent_observations_created':result['persistent_observations_created'],
 'samples':[{'session':r['session'],'ranks':r['ranks'],'cohort':r['eligible_cohort']} for r in result['rows']]},indent=2))
