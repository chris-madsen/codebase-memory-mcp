"""SOTA-inspired ranking screening on frozen native A graphs.

No production code. U: union and unchanged A scorer. D: max of full query
and exact-name clause (DisMax tie=0). W: FTS5 field weights with unchanged
A exact/label tiers, keeping A's candidate window. R: RRF k=60 on the
ordinary and exact-name lists. Same exact candidate evidence for all arms.
D/W/R scores differ from A; R in particular is not a BM25 score.
"""
import hashlib
import json
import math
from pathlib import Path
import random
import sqlite3
import statistics
import sys
import time
import replay
import positioned

CAP=2000
W_ORIG="bm25(nodes_fts, 1.0, 1.0, ?11, 1.0, 0.3)"
# A single predeclared diagnostic contrast, not a learned optimal weighting.
W_FIELDS="bm25(nodes_fts, 4.0, 1.0, ?11, 0.25, 0.3)"
EXCLUSION="(?7 IS NOT NULL OR n.label NOT IN ('File','Folder','Variable','Project'))"
ARMS=("A","U","D","W","R")

def ordered(rows):
    return sorted(rows,key=lambda x:(x[7],x[0]))

def exact_sql(source):
    sql=source["sql"]
    select=sql.split("FROM (",1)[0].replace("fts.base_rank",W_ORIG)
    where=sql.split("JOIN nodes n ON n.id = fts.rowid ",1)[1].split("ORDER BY rank, n.id ",1)[0]
    assert EXCLUSION in where
    where=where.replace(EXCLUSION,"n.label NOT IN ('File','Folder','Project') AND n.name=?12 COLLATE BINARY")
    assert where.startswith("WHERE n.project = ?2")
    where=where.replace("WHERE n.project = ?2","WHERE nodes_fts MATCH ?1 AND n.project = ?2",1)
    return select+"FROM nodes n INDEXED BY idx_nodes_name CROSS JOIN nodes_fts ON nodes_fts.rowid=n.id "+where+" LIMIT 2001"

def params(project,q,match,inner,limit,offset=0):
    return [match,project,limit,offset,inner,q.get("file_like"),q.get("label"),q["query"],q.get("kind_filter"),q.get("ns"),0.0 if q.get("label") else 1.0]

def candidate_channel(db,source,project,q,match):
    if q.get("label"):
        return [],None,"explicit label"
    names,paths,reason=positioned.evidence(q["query"])
    if reason not in ("whole identifier","name and path"):
        return [],None,reason
    sql=exact_sql(source)
    chosen=[]
    for name in names:
        p=params(project,q,match,CAP,CAP)+[name]
        rows=db.execute(sql,p).fetchall()
        if len(rows)>CAP:
            return [],None,"exact channel over cap"
        if not rows:
            continue
        if paths:
            witnesses={r[4] for r in rows if any(r[4]==p or ("/" not in p and r[4].rsplit("/",1)[-1]==p) for p in paths)}
            if len(witnesses)>1:
                return [],None,"ambiguous file witness"
            if not witnesses:
                continue
        chosen.append((name,rows))
        if len(chosen)>1:
            return [],None,"multiple exact names"
    if not chosen:
        return [],None,"no eligible exact name"
    name,rows=chosen[0]
    return ordered(rows),name,"exact channel"

def union(a,b):
    # All rows are scored using one original MATCH and A scorer here.
    result={r[0]:r for r in a}
    for r in b:
        if r[0] in result:
            assert r==result[r[0]],("score/identity parity",r,result[r[0]])
        result[r[0]]=r
    return ordered(result.values())

def exact_clause(db,source,project,q,name,allowed):
    # FTS literal clause, same corpus & existing native exact-name/type tiers.
    # Retain original MATCH membership from the common candidate channel.
    p=params(project,q,'"'+name+'"',CAP,CAP)+[name]
    p[7]=name
    return ordered(r for r in db.execute(exact_sql(source),p) if r[0] in allowed)

def dismax(full,clause):
    # Lucene DisMax tie=0, using negative rank (min rather than max).
    scores={r[0]:r for r in full}
    for r in clause:
        if r[0] not in scores or r[7]<scores[r[0]][7]:
            scores[r[0]]=r
    return ordered(scores.values())

def field_rank(db,source,project,q,match,inner,total,name,common):
    sql=source["sql"]
    assert sql.count(W_ORIG)==1 and "fts.base_rank" in sql and " AS base_rank" in sql
    # Keep candidate generation fixed: the inner ORDER BY base_rank uses
    # original A weights; only the outer scorer sees the new field score.
    weighted=sql.replace("fts.base_rank","fts.field_rank",1).replace(" AS base_rank"," AS base_rank, "+W_FIELDS+" AS field_rank",1)
    ordinary=db.execute(weighted,params(project,q,match,inner,total)).fetchall()
    exact=db.execute(exact_sql(source).replace(W_ORIG,W_FIELDS),params(project,q,match,CAP,CAP)+[name]).fetchall()
    result=union(ordinary,exact)
    assert {r[0] for r in result}=={r[0] for r in common},"field-weight candidate set changed"
    return result

def rrf(a,e):
    scores={}
    rows={}
    for channel in (a,e):
        for rank,r in enumerate(channel,1):
            scores[r[0]]=scores.get(r[0],0.0)+1/(60+rank)
            rows[r[0]]=r
    return ordered(tuple(rows[i][:-1])+(-s,) for i,s in scores.items())

def run(db,source,project,q):
    times={}
    start=time.perf_counter_ns()
    page,total,sat,match,phase=positioned.baseline(db,source,project,q)
    # Label-scoped path is not under investigation; leave native response intact.
    if q.get("label"):
        a=page(12,0)
        return {arm:a for arm in ARMS},total,sat,{"reason":"explicit label","name":None,"exact_count":0,"union_count":total,"times_ms":{}}
    assert total<=20000,("unsupported large exhaustive baseline",total)
    a=page(total,0)
    assert len(a)==total,("A ranked/count disagreement",len(a),total)
    times["baseline"]=(time.perf_counter_ns()-start)/1e6
    t=time.perf_counter_ns()
    e,name,reason=candidate_channel(db,source,project,q,match)
    times["exact_channel"]=(time.perf_counter_ns()-t)/1e6
    if not e:
        return {arm:a for arm in ARMS},total,sat,{"reason":reason,"name":name,"exact_count":0,"union_count":total,"times_ms":times}
    t=time.perf_counter_ns()
    u=union(a,e)
    times["U_merge"]=(time.perf_counter_ns()-t)/1e6
    t=time.perf_counter_ns()
    clause=exact_clause(db,source,project,q,name,{r[0] for r in e})
    d=dismax(u,clause)
    times["D_clause_and_merge"]=(time.perf_counter_ns()-t)/1e6
    t=time.perf_counter_ns()
    w=field_rank(db,source,project,q,match,phase["inner_limit"],total,name,u)
    times["W_second_pass"]=(time.perf_counter_ns()-t)/1e6
    t=time.perf_counter_ns()
    # Rank the exact list by the native exact query when available; retain
    # full-query rank for members that did not match the literal FTS clause.
    exact_list=dismax(e,clause)
    rr=rrf(a,exact_list)
    times["R_fusion"]=(time.perf_counter_ns()-t)/1e6
    for result in (u,d,w,rr):
        assert len(result)==len(u) and {r[0] for r in result}=={r[0] for r in u}
        assert not positioned.rank_inversions(result)
    return dict(zip(ARMS,(a,u,d,w,rr))),total,sat,{"name":name,"reason":reason,"exact_count":len(e),
        "union_count":len(u),"new_count":len(u)-total,"exact_literal_count":len(clause),"times_ms":times}

def metrics(rows,rels,N):
    if not rels:return None
    ids=[r[3] for r in rows[:N]]
    gains=[rels.get(x,0) for x in ids]
    def dcg(g):return sum((2**v-1)/math.log2(i+2) for i,v in enumerate(g))
    return {"recall":len(set(ids)&rels.keys())/len(rels),
            "mrr":next((1/(i+1) for i,v in enumerate(gains) if v),0),
            "judged_ndcg":dcg(gains)/dcg(sorted(rels.values(),reverse=True)[:N])}

def digest(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def canonical(rows):
    return [{"qn":r[3],"label":r[1],"file":r[4],"lines":f"{r[5]}-{r[6] if r[6]>r[5] else r[5]}" if r[5]>0 else "","rank":r[7]} for r in rows]

def main():
    repo,snapshot,dataset,out=map(lambda x:Path(x).resolve(),sys.argv[1:5])
    out.mkdir(parents=True,exist_ok=True)
    native=json.loads((snapshot/"native.json").read_text())
    spec=next(x for x in json.loads(dataset.read_text())["corpora"] if x["id"]==native["corpus"])
    graph=snapshot/"graph.db"
    assert native["A"]==replay.A and native["corpus_sha"]==spec["sha"]
    assert native["dataset_sha256"]==digest(dataset) and native["snapshot_sha256"]==digest(graph)
    assert native["sqlite"]==sqlite3.sqlite_version
    db=sqlite3.connect(graph.as_uri()+"?mode=ro&immutable=1",uri=True)
    db.execute("PRAGMA query_only=ON")
    project=native["project"]
    source=replay.extract(str(repo),replay.A)
    results=[]
    for q in spec["queries"]:
        rels={}
        missing=[]
        for r in q["qrels"]:
            rows=db.execute("SELECT qualified_name,label FROM nodes WHERE project=? AND name=? AND file_path=? AND start_line<=? AND end_line>=?",
                           (project,r["name"],r["file"],r["line"],r["line"])).fetchall()
            hits=[qn for qn,label in rows if r["label"] is None or label==r["label"]]
            if not hits:missing.append(r)
            for qn in hits:rels[qn]=r["grade"]
        result,total,sat,trace=run(db,source,project,q)
        expected=native["queries"][q["id"]]
        actual=canonical(result["A"][:12])
        assert len(actual)==len(expected["rows"]),(q["id"],"native parity row count")
        for a,b in zip(actual,expected["rows"]):
            assert all(a[key]==b[key] for key in ("qn","label","file","lines")),(q["id"],a,b)
            assert math.isclose(a["rank"],b["rank"],rel_tol=1e-12,abs_tol=1e-12),(q["id"],a,b)
        assert (total,sat,"gte" if sat else "eq")== (expected["total"],expected["saturated"],expected["relation"])
        record={"id":q["id"],"query":q["query"],"kind":q["kind"],"expected":rels,"missing":missing,
                "saturated":sat,"trace":trace,"arms":{}}
        for arm,rows in result.items():
            record["arms"][arm]={"rows":rows[:12],"metrics6":metrics(rows,rels,6),"metrics10":metrics(rows,rels,10),
                "ordinary_displaced":[r[3] for r in result["A"][:10] if r[0] not in {x[0] for x in rows[:10]}]}
        results.append(record)
        print("SOTA_QUERY",q["id"],json.dumps({"name":trace["name"],"reason":trace["reason"],"exact_count":trace["exact_count"],
            "metrics":{a:x["metrics10"] for a,x in record["arms"].items()}}),flush=True)
    db.close()
    assert digest(graph)==native["snapshot_sha256"]
    summary={}
    for arm in ARMS:
        variable=[x for x in results if x["kind"]=="variable" and x["expected"]]
        failures=[x["id"] for x in variable if x["arms"][arm]["metrics10"]["recall"]<1]
        regressions=[]
        for x in results:
            if x["kind"] not in ("broad","symbol") or not x["expected"]:continue
            for N in (6,10):
                a=x["arms"]["A"]["metrics"+str(N)]
                v=x["arms"][arm]["metrics"+str(N)]
                if any(v[k]+1e-12<a[k] for k in a):
                    regressions.append({"id":x["id"],"N":N,"A":a,"candidate":v})
        summary[arm]={"variable_queries_indexed":len(variable),"variable_misses_top10":failures,
                      "variable_recall6":statistics.mean(x["arms"][arm]["metrics6"]["recall"] for x in variable),
                      "variable_recall10":statistics.mean(x["arms"][arm]["metrics10"]["recall"] for x in variable),
                      "broad_symbol_regressions":regressions}
    report={"corpus":native["corpus"],"sqlite":sqlite3.sqlite_version,"snapshot_sha256":native["snapshot_sha256"],
            "native_parity_queries":len(results),"summary":summary,"queries":results,
            "note":"One screening pass; phase timings are diagnostic, not paired latency acceptance. Partial qrels."}
    (out/"sota.json").write_text(json.dumps(report,indent=2))
    print("SOTA_SUMMARY",native["corpus"],json.dumps(summary),flush=True)

if __name__=="__main__":
    main()
