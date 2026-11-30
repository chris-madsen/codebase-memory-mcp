import json, os, tempfile, pathlib, subprocess, sys, hashlib
sys.argv=['e2e.py',str(pathlib.Path('cbm/build/c/codebase-memory-mcp').resolve())]
sys.path.insert(0,'harness/upstream-cbm-validation')
import e2e
with tempfile.TemporaryDirectory() as tmp:
 p=pathlib.Path(tmp);repo=p/'large';cache=p/'cache';cache.mkdir(mode=0o700);e2e.fixture(repo,True)
 env=dict(os.environ,CBM_CACHE_DIR=str(cache),CBM_ALLOWED_ROOT=str(p))
 with open(e2e.BINARY,'rb') as f: sig=hashlib.file_digest(f,'sha256').hexdigest()
 params={'repo_path':str(repo),'mode':'full','_cbm_index_policy':{'index_max_files':'100','index_max_source_mb':'20','index_max_rss_mb':'1024','index_max_duration_seconds':'180'}}
 with open('lab/marker-index.log','w') as log:subprocess.run([e2e.BINARY,'cli','--index-worker','--index-worker-build',sig,'index_repository',json.dumps(params),'--response-out',str(p/'rsp'),'--index-worker-memory-budget-bytes','1073741824'],env=env,stdout=log,stderr=log,check=True)
 proj=json.loads(json.loads((p/'rsp').read_text())['content'][0]['text'])['project']
 def query(**kw):
  out=json.loads(subprocess.check_output(['lab/native-probe',proj,proj,json.dumps(dict(project=proj,format='json',**kw))],env=env,text=True))
  return json.loads(out['content'][0]['text'])
 files=[]
 for offset in range(3):
  d=query(name_pattern='^nativeScaleRefreshMarker$',limit=1,offset=offset)
  for g in d['groups']:
   row=dict(zip(d['cols'],g['rows'][0]))
   print(offset,row['label'],g['file'],d['total'])
   if row['label']=='Variable':files.append(g['file'])
  assert d['total']==3
 assert set(files)=={'src/settings.ts','src/second.ts'}
 d=query(query='Find nativeScaleRefreshMarker in src/settings.ts.',limit=6)
 assert all(r[1]!='Variable' for r in d['rows']);print('original unlabelled BM25:',d['total_relation'],d['total'],'named hits 0')
