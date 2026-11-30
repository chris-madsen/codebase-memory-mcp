"""Index the original native E2E corpus once, stop writers, then replay A/G/K.
This is native A parity plus experimental replay, not a native K binary.
"""
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
import replay
import positioned

binary=Path(sys.argv[1]).resolve()
git_repo=Path(sys.argv[2]).resolve()
output=Path(sys.argv[3]).resolve()
output.mkdir(parents=True,exist_ok=True)
sys.argv[1]=str(binary)
from fixture_upstream import fixture,call,result_rows,MARKER

def canonical(rows):
    return [{"qn":r[3],"label":r[1],"file":r[4],"lines":f"{r[5]}-{r[6] if r[6]>r[5] else r[5]}" if r[5]>0 else "","rank":r[7]} for r in rows]

with tempfile.TemporaryDirectory(prefix="cbm-positioned-native-") as work:
    root=Path(work)
    corpus=root/"large"
    fixture(corpus,True)
    cache,runtime=root/"cache",root/"runtime"
    cache.mkdir(mode=0o700)
    runtime.mkdir(mode=0o700)
    env=dict(os.environ,CBM_CACHE_DIR=str(cache),CBM_RUNTIME_DIR=str(runtime),CBM_ALLOWED_ROOT=work)
    native=[]
    names=set()
    queries=[{"query":MARKER},{"query":f"Find {MARKER} in src/settings.ts."},
             {"query":MARKER,"label":"Variable"},{"query":"nativeScaleFreshCallable"},
             {"query":"nativeScaleRefresh"},{"query":MARKER.lower()}]
    try:
        index=call(env,"index_repository",{"repo_path":str(corpus),"mode":"full","persistence":True})
        assert index["status"]=="indexed",index
        project=index["project"]
        for file in ("src/settings.ts","src/second.ts"):
            outline=call(env,"get_file_outline",{"project":project,"file_path":file,"format":"json"})
            rows=[dict(zip(outline["cols"],r)) for r in outline["rows"]]
            named=[r for r in rows if r["label"]=="Variable" and r["name"]==MARKER]
            assert len(named)==1,named
            qn=named[0]["qn"]
            names.add(qn)
            snippet=call(env,"get_code_snippet",{"project":project,"qualified_name":qn,"source_mode":"full","format":"json"})
            assert snippet["label"]=="Variable" and snippet["qualified_name"]==qn and snippet["file_path"].endswith(file)
            assert snippet["start_line"]==1 and snippet["end_line"]==1 and snippet["source"].strip()==(corpus/file).read_text().splitlines()[0]
        for q in queries:
            for limit,offset in ((6,0),(10,0),(3,3),(3,6)):
                d=call(env,"search_graph",{"project":project,"format":"json","limit":limit,"offset":offset,**q})
                # The original helper assumes an in-range offset. Test empty
                # out-of-range pages without imposing that invalid assumption.
                if offset>d["total"]:
                    assert d["search_mode"]=="bm25" and d["rows"]==[] and d["returned"]==0 and not d["has_more"],d
                    rows=[]
                else:
                    rows=result_rows(d,offset)
                native.append((q,limit,offset,d,rows))
        for q,limit,offset,d,rows in native:
            if q==queries[2] and offset==0:
                assert names <= {r["qn"] for r in rows}
            if q in queries[:2] and offset==0:
                assert not names & {r["qn"] for r in rows}
                assert d["total_relation"]=="gte",d
    finally:
        subprocess.run([binary,"daemon","stop"],env=env,check=True,timeout=90)
    # Persistent graph is discovered from the actual cache and checked for
    # project identity. Do not copy a live WAL database.
    graph=cache/(project+".db")
    assert graph.is_file(),(graph,list(cache.rglob("*.db")))
    snap=output/"marker.db"
    subprocess.run([sys.executable,str(Path(__file__).with_name("freeze.py")),str(graph),str(snap)],check=True)
    with snap.open("rb") as f: digest=hashlib.file_digest(f,"sha256").hexdigest()
    db=sqlite3.connect(snap.as_uri()+"?mode=ro&immutable=1",uri=True)
    db.execute("PRAGMA query_only=ON")
    assert db.execute("SELECT COUNT(*) FROM nodes WHERE project=? AND label='Function'",(project,)).fetchone()[0]>=2105
    source={a:replay.extract(str(git_repo),v) for a,v in (("A",replay.A),("G",replay.G))}
    parity=[]
    for q,limit,offset,d,native_rows in native:
        rows,total,sat=replay.native(db,source["A"],"A",project,q,limit,offset)
        actual=canonical(rows)
        assert len(actual)==len(native_rows),(q,actual,native_rows)
        for actual_row,want in zip(actual,native_rows):
            assert all(actual_row[k]==want[k] for k in ("qn","label","file","lines")),(q,actual_row,want)
            assert math.isclose(actual_row["rank"],want["rank"],rel_tol=1e-12,abs_tol=1e-12),(q,actual_row,want)
        assert total==d["total"] and sat==d.get("candidate_window_saturated",False),(q,total,sat,d)
        assert ("gte" if sat else "eq")==d["total_relation"]
        parity.append({"query":q,"limit":limit,"offset":offset,"total":total,"saturated":sat})
    report=[]
    for q in queries[:2]:
        arms=["A","G","K6","K10"]
        rng=random.Random(3131)
        measured={}
        for repeat in range(6):
            rng.shuffle(arms)
            for arm in arms:
                started=time.perf_counter_ns()
                if arm in ("A","G"):
                    rows,total,sat=replay.native(db,source[arm],arm,project,q,limit=10)
                    trace={}
                else:
                    rows,total,sat,trace=positioned.position(db,source["A"],project,q,int(arm[1:]),10)
                elapsed=(time.perf_counter_ns()-started)/1e6
                record={"rows":canonical(rows),"total":total,"saturated":sat,
                        "top6_hits":len(names & {r[3] for r in rows[:6]}),
                        "inversions":positioned.rank_inversions(rows)}
                prev=measured.setdefault(arm,{"record":record,"samples_ms":[],"trace":trace})
                assert prev["record"]==record
                if repeat:prev["samples_ms"].append(elapsed)
        assert measured["A"]["record"]["top6_hits"]==0
        assert measured["K6"]["record"]["top6_hits"]==2
        assert measured["K10"]["record"]["top6_hits"]==0
        report.append({"query":q,"arms":measured})
    # Preserve the frozen DB and record its hash; confirm it did not change.
    db.close()
    with snap.open("rb") as f: assert hashlib.file_digest(f,"sha256").hexdigest()==digest
    data={"A":replay.A,"G":replay.G,"sqlite":sqlite3.sqlite_version,"snapshot_sha256":digest,
          "project":project,"native_parity":parity,"queries":report,
          "accepted":False,"reason":"positional merge not certified; evaluate rank inversions"}
    (output/"native-marker.json").write_text(json.dumps(data,indent=2))
    print("NATIVE_A_PARITY",len(parity),"SNAPSHOT_SHA256",digest,flush=True)
    for result in report:
        print("NATIVE_SNAPSHOT_RESULT",json.dumps({"query":result["query"],"arms":{arm:{k:v for k,v in x["record"].items() if k!="rows"} for arm,x in result["arms"].items()}}),flush=True)
