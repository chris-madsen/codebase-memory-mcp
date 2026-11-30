import json,subprocess,os,tempfile,shutil,pathlib,sqlite3
root=pathlib.Path.cwd()
for corpus in ['zod','django']:
 cache=pathlib.Path(tempfile.mkdtemp())
 proj=sqlite3.connect('file:lab/'+corpus+'.db?immutable=1&mode=ro',uri=True).execute('select project from nodes limit 1').fetchone()[0]
 shutil.copyfile('lab/'+corpus+'.db',cache/(proj+'.db'))
 for symbol in (['cuid2','_parse','parse'] if corpus=='zod' else ['validate_email','EMPTY_VALUES']):
  args={'project':proj,'name_pattern':'^'+symbol+'$','format':'json','limit':100}
  env=dict(os.environ,CBM_CACHE_DIR=str(cache))
  res=subprocess.run([str(root/'lab/native-probe'),proj,proj,json.dumps(args)],capture_output=True,text=True,env=env,check=True)
  out=json.loads(res.stdout); d=out.get('structuredContent') or json.loads(out['content'][0]['text'])
  rows=[dict(zip(d['cols'],r)) for grp in d['groups'] for r in grp['rows']]
  assert rows and all(r['name'].lower()==symbol.lower() for r in rows)
  print(corpus,symbol,d['total'],sorted({r['label'] for r in rows}),flush=True)
 shutil.rmtree(cache)
