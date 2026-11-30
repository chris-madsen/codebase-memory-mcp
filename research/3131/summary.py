"""Print per-query regressions, label equality and indexability for each replay."""
import json,statistics,sys
for file in sys.argv[1:]:
 d=json.load(open(file))
 print(d['corpus'],len(d['queries']),d['sqlite'])
 for arm in ['G','H']:
  bad=[];labels=[];unavailable=[];v=0
  for q in d['queries']:
   kind=q['id'].split(':')[0]; a=q['A']; x=q[arm]
   if not q['expected']: unavailable.append(q['id']);continue
   if kind in ('broad','symbol') and any(i+1e-10<j for i,j in zip(x['metrics'],a['metrics'])):bad.append((q['id'],a['metrics'],x['metrics']))
   if kind=='variable':
    v+=1
    if x['metrics'][0]!=1:bad.append((q['id'],x['metrics']))
   if kind=='label' and any(x[f]!=a[f] for f in ['rows','total','saturated']):labels.append(q['id'])
  print(arm,'indexed variable cases',v,'failures',bad,'label differences',labels,'unjudged',unavailable)
