"""Experimental K=6/K=10 positional merge over A. Never used by production.
Raw Variable ranks use A's actual BM25 weights and existing exact-name tiers.
A nonmonotone published rank is a rejection, not an invitation to fabricate scores.
"""
import json
import re
import time
from pathlib import PurePosixPath
import replay

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
LEX = re.compile(r"[A-Za-z0-9_./-]+")
# Bound the experimental parser to the same short-ASCII input domain as replay.
# Do not extract a substring of a Unicode identifier or an unsupported path.
def evidence(raw):
    if not raw.isascii() or not 0 < len(raw.encode()) < 200:
        return [], [], "unsupported input"
    if re.search(r"[^A-Za-z0-9_./\-\s?!.:,;()'\""+chr(96)+r"]", raw):
        return [], [], "unsupported punctuation"
    if re.search(r"['\""+chr(96)+r"][^'\""+chr(96)+r"]*\s[^'\""+chr(96)+r"]*['\""+chr(96)+r"]",raw):
        return [], [], "unsupported quoted multiword literal"
    if IDENT.fullmatch(raw.strip()):
        return [raw.strip()], [], "whole identifier"
    words = [x.rstrip(".") for x in LEX.findall(raw)]
    names = list(dict.fromkeys(x for x in words if IDENT.fullmatch(x)))
    paths = list(dict.fromkeys(x for x in words if "." in x or "/" in x))
    if any(x.startswith("/") or x.startswith("./") or ".." in PurePosixPath(x).parts for x in paths):
        return [], [], "unsupported path"
    return names, paths, "name and path" if paths else "no file witness"

# One lookup and up to three *eligible* rows, with all filters before LIMIT.
# This score is identical to A's existing score for a Variable in an unscoped
# MATCH; it is not an adjusted positional score.
EXTRA = """SELECT n.id,n.label,n.name,n.qualified_name,n.file_path,n.start_line,n.end_line,
 bm25(nodes_fts,1.0,1.0,1.0,1.0,0.3)
 - CASE WHEN n.name=?3 THEN 30.0 WHEN lower(n.name)=lower(?3) THEN 20.0 ELSE 0.0 END
 FROM nodes n INDEXED BY idx_nodes_name CROSS JOIN nodes_fts ON nodes_fts.rowid=n.id
 WHERE n.project=?1 AND n.name=?2 COLLATE BINARY AND n.label='Variable' AND nodes_fts MATCH ?4
 AND (?5 IS NULL OR n.file_path LIKE ?5)
 AND (?6 IS NULL OR CASE WHEN json_valid(n.properties) THEN json_extract(n.properties,'$.kind') END=?6)
 AND (?7 IS NULL OR CASE WHEN json_valid(n.properties) THEN json_extract(n.properties,'$.obj_key') END
 LIKE ('%/%/' || replace(replace(replace(?7,'\\','\\\\'),'%','\\%'),'_','\\_') || '/%') ESCAPE '\\') LIMIT 3"""
# Witness uses the same eligibility predicates, independent of candidate LIMIT.
# Find at most two distinct matching files, since >1 means ambiguous.
WITNESS = """SELECT DISTINCT n.file_path
 FROM nodes n INDEXED BY idx_nodes_name CROSS JOIN nodes_fts ON nodes_fts.rowid=n.id
 WHERE n.project=?1 AND n.name=?2 COLLATE BINARY AND n.label='Variable' AND nodes_fts MATCH ?4
 AND (?5 IS NULL OR n.file_path LIKE ?5)
 AND (?6 IS NULL OR CASE WHEN json_valid(n.properties) THEN json_extract(n.properties,'$.kind') END=?6)
 AND (?7 IS NULL OR CASE WHEN json_valid(n.properties) THEN json_extract(n.properties,'$.obj_key') END
 LIKE ('%/%/' || replace(replace(replace(?7,'\\','\\\\'),'%','\\%'),'_','\\_') || '/%') ESCAPE '\\')
 AND EXISTS (SELECT 1 FROM json_each(?8) p WHERE n.file_path=p.value
 OR (instr(p.value,'/')=0 AND substr(n.file_path,-length(p.value)-1)='/'||p.value))
 LIMIT 2"""

def baseline(db, source, project, q):
    raw=q["query"]
    tokens=re.findall("[A-Za-z0-9_]+",raw)
    assert tokens and len(raw.encode())<200, "outside exact native replay domain"
    label=q.get("label")
    match=" OR ".join(tokens)
    if label:
        assert IDENT.fullmatch(label), "outside native label replay domain"
        match=f'({match}) AND label : "{label}"'
    p=[match,project,10,0,replay.WINDOW,q.get("file_like"),label,raw,q.get("kind_filter"),q.get("ns"),0.0 if label else 1.0]
    started=time.perf_counter_ns()
    sat=db.execute(source["probe_sql"],(match,replay.WINDOW)).fetchone() is not None
    probe_ms=(time.perf_counter_ns()-started)/1e6
    p[4]=-1 if sat and (p[5] or p[8] or p[9]) else replay.WINDOW
    def count():
        c=p.copy()
        c[2]=p[4]
        return db.execute(source["count_sql"],replay.bind(source["count_sql"],c)).fetchone()[0]
    started=time.perf_counter_ns()
    total=count()
    if sat and not total and p[4]!=-1:
        p[4]=-1
        total=count()
    count_ms=(time.perf_counter_ns()-started)/1e6
    def page(limit,offset):
        c=p.copy()
        c[2:4]=[limit,offset]
        return db.execute(source["sql"],replay.bind(source["sql"],c)).fetchall()
    return page,total,sat and p[4]!=-1,match,{"probe_ms":probe_ms,"count_ms":count_ms,"inner_limit":p[4]}

def extras(db,project,q,match):
    if q.get("label"):
        return [],{"reason":"explicit label"}
    names,paths,reason=evidence(q["query"])
    if reason not in ("whole identifier","name and path"):
        return [],{"reason":reason}
    confirmed=[]
    params=lambda name:(project,name,q["query"],match,q.get("file_like"),q.get("kind_filter"),q.get("ns"))
    started=time.perf_counter_ns()
    witness_ms=0.0
    lookup_ms=0.0
    for name in names:
        hit=[]
        if paths:
            start=time.perf_counter_ns()
            hit=[r[0] for r in db.execute(WITNESS,(*params(name),json.dumps(paths)))]
            witness_ms+=(time.perf_counter_ns()-start)/1e6
            if len(hit)>1:
                return [],{"reason":"ambiguous file witness","name":name,"paths":hit}
            if not hit:
                continue
        start=time.perf_counter_ns()
        rows=db.execute(EXTRA,params(name)).fetchall()
        lookup_ms+=(time.perf_counter_ns()-start)/1e6
        if rows:
            confirmed.append((name,hit,rows))
        if len(confirmed)>1:
            return [],{"reason":"multiple confirmed names"}
    timing={"witness_ms":witness_ms,"lookup_ms":lookup_ms,"extras_ms":(time.perf_counter_ns()-started)/1e6}
    if not confirmed:
        return [],{"reason":"no eligible declaration",**timing}
    name,hit,rows=confirmed[0]
    trace={"name":name,"paths":hit,"eligible_up_to_three":len(rows),**timing}
    if len(rows)>2:
        return [],{"reason":"more than two eligible declarations",**trace}
    assert all(r[1]=="Variable" and r[2]==name for r in rows)
    return sorted(rows,key=lambda r:(r[4] not in hit,r[4],r[3],r[0])),{"reason":"insert",**trace}

def merge_page(base,total,e,k,limit,offset):
    assert k in (6,10) and 0<=len(e)<=2 and limit>0 and offset>=0
    m=len(e)
    p=min(total,k-m)
    end=offset+limit
    result=[]
    # Intersect the page with each logical segment; no fetch-all or deep-prefix
    # expansion. Both A spans use offsets into the original ranked sequence.
    for lo,hi,kind in ((0,p,"B0"),(p,p+m,"E"),(p+m,total+m,"B1")):
        a,z=max(lo,offset),min(hi,end)
        if a>=z:
            continue
        if kind=="E":
            result.extend(e[a-p:z-p])
        else:
            result.extend(base(z-a,a-(m if kind=="B1" else 0)))
    return result

def position(db,source,project,q,k,limit=10,offset=0):
    base,total,sat,match,timing=baseline(db,source,project,q)
    e,trace=extras(db,project,q,match)
    start=time.perf_counter_ns()
    rows=merge_page(base,total,e,k,limit,offset)
    timing["page_ms"]=(time.perf_counter_ns()-start)/1e6
    assert len({r[0] for r in rows})==len(rows), "non-disjoint results"
    return rows,total+len(e),sat,{"extras":e,"baseline_total":total,"trace":trace,"timing":timing}

def rank_inversions(rows):
    # Existing A contract: lower published score is better; ID breaks ties.
    return [[a[3],a[7],b[3],b[7]] for a,b in zip(rows,rows[1:]) if (a[7],a[0])>(b[7],b[0])]
