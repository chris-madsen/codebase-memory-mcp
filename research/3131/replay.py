"""Read-only A/G/H replay on a single CBM graph. Requires the two forks' revisions locally."""
import argparse
import hashlib
import json
import math
import pathlib
import random
import re
import sqlite3
import statistics
import subprocess
import tempfile
import time

A = 'd5e39e5a4838bbc6988dae487dbdb75fa914b64f'
G = '2d4e67da0dd9eed400f6568798966c15cf11a417'
WINDOW = 2000

def extract(repo, sha):
    def source(path):
        return subprocess.check_output(['git','-C',repo,'show',sha+':'+path],text=True)
    src = source('src/mcp/mcp.c')
    defs = source('src/foundation/constants.h') + '\n' + src
    macros = []
    for name in ['BM25_WEIGHTS','BM25_UNLABELLED_EXCLUSION','CBM_SQL_TYPE_LIKE_LABELS','CBM_SQL_RELATION_LABELS'] + (['BM25_EXACT_VARIABLE'] if sha == G else []):
        lines = iter(defs.splitlines())
        line = next(l for l in lines if l.startswith('#define '+name+' '))
        macros.append(line)
        while line.endswith('\\'):
            line = next(lines)
            macros.append(line)
    strings = {}
    for name,fn in [('sql','char *bm25_search'),('probe_sql','bool bm25_window_saturated'),('count_sql','int bm25_count_candidates')]:
        start = src.index('const char *'+name+' =', src.index('static '+fn+'('))
        end = src.index(';\n',start)
        strings[name] = src[start:end+1]
    c = '#include <stdio.h>\n' + '\n'.join(macros) + '\nint main(void){\n'
    for name, declaration in strings.items():
        c += declaration+'\nputs('+name+');\n'
    with tempfile.TemporaryDirectory() as tmp:
        path=pathlib.Path(tmp)
        (path/'dump.c').write_text(c+'return 0;}\n')
        subprocess.run(['cc',path/'dump.c','-o',path/'dump'],check=True)
        return dict(zip(strings,subprocess.check_output([path/'dump'],text=True).splitlines(),strict=True))

def bind(sql,params):
    return params[:max(int(n) for n in re.findall(r'\?(\d+)',sql))]

def native(db,s,arm,project,q,limit=10,offset=0):
    raw=q['query']
    tokens=re.findall('[A-Za-z0-9_]+',raw)
    assert len(raw.encode()) < 200 and tokens # benchmark only
    match=' OR '.join(tokens)
    label=q.get('label')
    if label: match='('+match+') AND label : "'+label+'"'
    p=[match,project,limit,offset,WINDOW,q.get('file_like'),label,raw,q.get('kind_filter'),q.get('ns'),0.0 if label else 1.0,json.dumps(tokens)]
    sat=db.execute(s['probe_sql'],(match,WINDOW)).fetchone() is not None
    needs_full=bool(p[5] or p[8] or p[9])
    if arm=='G' and sat and not label:
        needs_full |= db.execute("SELECT 1 FROM json_each(?) t CROSS JOIN nodes n INDEXED BY idx_nodes_name WHERE n.project=? AND n.name=t.value AND n.label='Variable' LIMIT 1",(p[-1],project)).fetchone() is not None
    p[4]=-1 if sat and needs_full else WINDOW
    def count():
        c=p.copy()
        c[2]=p[4]
        return db.execute(s['count_sql'],bind(s['count_sql'],c)).fetchone()[0]
    total=count()
    if sat and not total and p[4]!=-1:
        p[4]=-1
        total=count()
    return db.execute(s['sql'],bind(s['sql'],p)).fetchall(),total,sat and p[4]!=-1

def evidence(db,project,raw):
    # A literal whole name, a quoted name, or name and source path corroborated
    # by the same definition. No language-specific stop words or case boosts.
    words=re.findall(r'[\w./$-]+',raw)
    names={w for w in words if w.isidentifier()}
    if raw.isidentifier(): return {raw}
    quoted=set(re.findall(r'`([^\s`]+)`',raw))
    paths={w.rstrip('.') for w in words if '.' in w.rstrip('.') or '/' in w}
    selected=set(quoted)
    if not paths: return selected
    for name in names:
        locations=db.execute("SELECT file_path FROM nodes WHERE project=? AND name=? AND label NOT IN ('File','Folder','Project')",(project,name))
        if any(file in paths or file.rsplit('/',1)[-1] in paths for file, in locations):
            selected.add(name)
    return selected

def hybrid(db,s,project,q,limit=10,offset=0):
    if q.get('label'): return native(db,s,'A',project,q,limit,offset)
    raw=q['query']
    names=evidence(db,project,raw)
    if not names: return native(db,s,'A',project,q,limit,offset)
    # A excludes every Variable. Disjoint sets permit exact local addition.
    # Fetch offset+limit from each channel; a merge never needs a deeper row.
    ordinary,total,sat=native(db,s,'A',project,q,offset+limit)
    select="""FROM json_each(?1) t CROSS JOIN nodes n INDEXED BY idx_nodes_name
      CROSS JOIN nodes_fts ON nodes_fts.rowid=n.id
      WHERE nodes_fts MATCH ?6 AND n.project=?2 AND n.name=t.value AND n.label='Variable'
      AND (?3 IS NULL OR n.file_path LIKE ?3)
      AND (?4 IS NULL OR CASE WHEN json_valid(n.properties) THEN json_extract(n.properties,'$.kind') END=?4)
      AND (?5 IS NULL OR CASE WHEN json_valid(n.properties) THEN json_extract(n.properties,'$.obj_key') END
      LIKE ('%/%/' || replace(replace(replace(?5,'\\','\\\\'),'%','\\%'),'_','\\_') || '/%') ESCAPE '\\')"""
    p=(json.dumps(sorted(names)),project,q.get('file_like'),q.get('kind_filter'),q.get('ns'),' OR '.join(re.findall('[A-Za-z0-9_]+',raw)))
    size=db.execute('SELECT count(*) '+select,p).fetchone()[0]
    # Keep G's conservative secondary tier for whole-name homonyms.
    # Decide once per request instead of for every FTS candidate.
    ambiguous=raw in names and db.execute("SELECT 1 FROM nodes WHERE project=? AND name=? AND label NOT IN ('File','Folder','Project','Variable') LIMIT 1",(project,raw)).fetchone() is not None
    boost=20 if ambiguous else 30
    extra=db.execute('SELECT n.id,n.label,n.name,n.qualified_name,n.file_path,n.start_line,n.end_line,bm25(nodes_fts,1.0,1.0,1.0,1.0,0.3)-?8 AS rank '+select+' ORDER BY rank,n.id LIMIT ?7',(*p,offset+limit,boost)).fetchall()
    items=sorted(ordinary+extra,key=lambda row:(row[7],row[0]))
    return items[offset:offset+limit],total+size,sat

def metrics(rows,rels):
    if not rels:return None
    gains=[rels.get(r[3],0) for r in rows]
    def dcg(g):return sum((2**v-1)/math.log2(i+2) for i,v in enumerate(g))
    return [sum(bool(x) for x in gains)/len(rels), next((1/(i+1) for i,v in enumerate(gains) if v),0),dcg(gains)/dcg(sorted(rels.values(),reverse=True)[:10])]

def main():
    p=argparse.ArgumentParser()
    for k in ['repo','snapshot','dataset','corpus','output']:p.add_argument(k)
    p.add_argument('--repeats',type=int,default=1)
    opts=p.parse_args()
    db=sqlite3.connect(pathlib.Path(opts.snapshot).resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
    db.execute('PRAGMA query_only=ON')
    project,=db.execute('select distinct project from nodes').fetchone()
    src={a:extract(opts.repo,v) for a,v in [('A',A),('G',G)]}
    spec=next(x for x in json.loads(pathlib.Path(opts.dataset).read_text())['corpora'] if x['id']==opts.corpus)
    results=[]
    rng=random.Random(3131)
    for q in spec['queries']:
        rels={}
        for r in q['qrels']:
            for qn, in db.execute('select qualified_name from nodes where project=? and name=? and file_path=? and start_line<=? and end_line>=? and (? is null or label=?)',(project,r['name'],r['file'],r['line'],r['line'],r['label'],r['label'])):rels[qn]=r['grade']
        out={'id':q['id'],'expected':rels}
        for rep in range(opts.repeats):
            arms=['A','G','H']
            rng.shuffle(arms)
            for arm in arms:
                start=time.perf_counter_ns()
                rows,total,sat=hybrid(db,src['A'],project,q) if arm=='H' else native(db,src[arm],arm,project,q)
                elapsed=(time.perf_counter_ns()-start)/1e6
                val=dict(rows=rows,total=total,saturated=sat,metrics=metrics(rows,rels))
                old=out.setdefault(arm,dict(ms=[],**val))
                assert all(val[k]==old[k] for k in val)
                old['ms'].append(elapsed)
        results.append(out)
    pathlib.Path(opts.output).write_text(json.dumps({'corpus':opts.corpus,'sqlite':sqlite3.sqlite_version,'queries':results}))
if __name__=='__main__':main()
