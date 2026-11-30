"""Replay all four alternatives on a verified, read-only native graph."""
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
import positioned as k

repo,snapshot,dataset,out=map(lambda x:Path(x).resolve(),sys.argv[1:5])
repeats=int(sys.argv[5]) if len(sys.argv)>5 else 3
assert repeats>0
out.mkdir(parents=True,exist_ok=True)
def digest(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
native=json.loads((snapshot/"native.json").read_text())
spec=next(x for x in json.loads(dataset.read_text())["corpora"] if x["id"]==native["corpus"])
graph=snapshot/"graph.db"
assert native["A"]==replay.A and native["corpus_sha"]==spec["sha"]
assert native["dataset_sha256"]==digest(dataset) and native["snapshot_sha256"]==digest(graph)
assert native["sqlite"]==sqlite3.sqlite_version
db=sqlite3.connect(graph.as_uri()+"?mode=ro&immutable=1",uri=True)
db.execute("PRAGMA query_only=ON")
project=native["project"]
src={a:replay.extract(str(repo),v) for a,v in (("A",replay.A),("G",replay.G))}
def canonical(rows):
    return [{"qn":r[3],"label":r[1],"file":r[4],"lines":f"{r[5]}-{r[6] if r[6]>r[5] else r[5]}" if r[5]>0 else "","rank":r[7]} for r in rows]
def check_native(qid,rows,total,sat):
    want=native["queries"][qid]
    got=canonical(rows)
    assert len(got)==len(want["rows"]),(qid,"native row count")
    for a,b in zip(got,want["rows"]):
        assert all(a[key]==b[key] for key in ("qn","label","file","lines")),(qid,a,b)
        assert math.isclose(a["rank"],b["rank"],rel_tol=1e-12,abs_tol=1e-12),(qid,a,b)
    assert (total,sat,"gte" if sat else "eq")== (want["total"],want["saturated"],want["relation"]),(qid,"metadata")
def metrics(rows,rels,N):
    if not rels:return None
    ids=[r[3] for r in rows[:N]]
    gains=[rels.get(x,0) for x in ids]
    def dcg(g):return sum((2**v-1)/math.log2(i+2) for i,v in enumerate(g))
    return {"recall":len(set(ids)&rels.keys())/len(rels),
            "mrr":next((1/(i+1) for i,v in enumerate(gains) if v),0),
            "judged_ndcg":dcg(gains)/dcg(sorted(rels.values(),reverse=True)[:N])}
results=[]
rng=random.Random(3131)
for q in spec["queries"]:
    rels={}
    unavailable=[]
    for r in q["qrels"]:
        found=list(db.execute("SELECT qualified_name,label FROM nodes WHERE project=? AND name=? AND file_path=? AND start_line<=? AND end_line>=?",
                              (project,r["name"],r["file"],r["line"],r["line"])))
        matching=[qn for qn,label in found if r["label"] is None or label==r["label"]]
        if not matching:
            unavailable.append({"name":r["name"],"file":r["file"],"actual_labels":[v[1] for v in found]})
        for qn in matching:rels[qn]=r["grade"]
    baseline=replay.native(db,src["A"],"A",project,q,12)
    check_native(q["id"],*baseline)
    arms={}
    for repeat in range(repeats+1):
        order=["A","G","K6","K10"]
        rng.shuffle(order)
        for arm in order:
            start=time.perf_counter_ns()
            if arm=="A":
                page,total,sat,_,phase=k.baseline(db,src["A"],project,q)
                t=time.perf_counter_ns()
                rows=page(12,0)
                phase["page_ms"]=(time.perf_counter_ns()-t)/1e6
                trace={}
            elif arm=="G":
                rows,total,sat=replay.native(db,src["G"],"G",project,q,12)
                phase={}
                trace={}
            else:
                rows,total,sat,trace=k.position(db,src["A"],project,q,int(arm[1:]),12)
                phase=trace.pop("timing")
                phase.update({key:v for key,v in trace["trace"].items() if key.endswith("_ms")})
                trace["trace"]={key:v for key,v in trace["trace"].items() if not key.endswith("_ms")}
            elapsed=(time.perf_counter_ns()-start)/1e6
            record={"rows":rows,"total":total,"saturated":sat,"metrics6":metrics(rows,rels,6),
                    "metrics10":metrics(rows,rels,10),"rank_inversions":k.rank_inversions(rows),"trace":trace}
            previous=arms.setdefault(arm,{"record":record,"samples_ms":[],"phases":[]})
            assert previous["record"]==record,(q["id"],arm,"non-deterministic")
            if repeat:
                previous["samples_ms"].append(elapsed)
                previous["phases"].append(phase)
    a=arms["A"]["record"]
    for arm in ("K6","K10"):
        x=arms[arm]["record"]
        assert x["saturated"]==a["saturated"]
        extras=x["trace"]["extras"]
        assert x["total"]==a["total"]+len(extras)
        assert [r for r in x["rows"] if r not in extras]==a["rows"][:len(x["rows"])-sum(r in extras for r in x["rows"])]
        if q.get("label"):assert x["rows"]==a["rows"]
        x["displaced_top10"]=[r for r in a["rows"][:10] if r not in x["rows"][:10]]
    result={"id":q["id"],"kind":q["kind"],"query":q["query"],"expected":rels,"unavailable":unavailable,"arms":arms}
    results.append(result)
    print("POSITIONED_QUERY",native["corpus"],q["id"],json.dumps({arm:{"metrics6":v["record"]["metrics6"],
          "metrics10":v["record"]["metrics10"],"inversions":len(v["record"]["rank_inversions"])} for arm,v in arms.items()}),flush=True)
def distribution(xs):
    if not xs:return None
    return {"p50":statistics.median(xs),"p95":sorted(xs)[math.ceil(.95*len(xs))-1]}
summary={}
for arm in ("A","G","K6","K10"):
    by_kind={}
    for kind in sorted({q["kind"] for q in results}):
        rows=[q for q in results if q["kind"]==kind]
        by_kind[kind]={"queries":len(rows),"rank_inversions":sum(bool(q["arms"][arm]["record"]["rank_inversions"]) for q in rows)}
        for N in (6,10):
            judged=[q["arms"][arm]["record"]["metrics"+str(N)] for q in rows if q["expected"]]
            by_kind[kind]["metrics"+str(N)]={m:statistics.mean(x[m] for x in judged) for m in judged[0]} if judged else {}
    sat=[q for q in results if q["arms"]["A"]["record"]["saturated"]]
    summary[arm]={"by_kind":by_kind,"saturated_timing_ms":distribution([v for q in sat for v in q["arms"][arm]["samples_ms"]]),
                  "ordinary_timing_ms":distribution([v for q in results if q not in sat for v in q["arms"][arm]["samples_ms"]])}
db.close()
assert digest(graph)==native["snapshot_sha256"]
report={"corpus":native["corpus"],"A":replay.A,"G":replay.G,"sqlite":sqlite3.sqlite_version,
        "snapshot_sha256":native["snapshot_sha256"],"native_parity_queries":len(results),
        "summary":summary,"queries":results,"accepted":False,
        "note":"Partial relevance judgments. Rank inversions are blocking. No performance threshold has been approved."}
(out/"positioned-results.json").write_text(json.dumps(report,indent=2))
print("POSITIONED_SUMMARY",native["corpus"],json.dumps(summary,sort_keys=True),flush=True)
