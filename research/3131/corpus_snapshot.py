"""Capture an exact native A index once and freeze it after stopping all writers."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import replay

binary,corpus,dataset=map(lambda x:Path(x).resolve(),sys.argv[1:4])
corpus_id=sys.argv[4]
out=Path(sys.argv[5]).resolve()
out.mkdir(parents=True,exist_ok=True)
spec=next(x for x in json.loads(dataset.read_text())["corpora"] if x["id"]==corpus_id)
assert subprocess.check_output(["git","-C",corpus,"rev-parse","HEAD"],text=True).strip()==spec["sha"]
for q in spec["queries"]:
    for r in q["qrels"]:
        line=(corpus/r["file"]).read_text(errors="replace").splitlines()[r["line"]-1].strip()
        assert line.startswith(r["evidence"]),(q["id"],r,line)
with tempfile.TemporaryDirectory(prefix="cbm-frozen-") as work:
    root=Path(work)
    cache,runtime=root/"cache",root/"runtime"
    cache.mkdir(mode=0o700)
    runtime.mkdir(mode=0o700)
    env=dict(os.environ,CBM_CACHE_DIR=str(cache),CBM_RUNTIME_DIR=str(runtime),CBM_ALLOWED_ROOT=str(corpus.parent))
    def tool(name,args,timeout=240):
        p=subprocess.run([binary,"cli",name,json.dumps(args)],env=env,cwd=corpus,text=True,capture_output=True,timeout=timeout)
        assert p.returncode==0,(name,p.returncode,p.stderr[-4000:])
        data=json.loads(p.stdout)
        if "content" in data:
            assert not data.get("isError"),data
            data=data.get("structuredContent") or json.loads(data["content"][0]["text"])
        assert "error" not in data,(name,data)
        return data
    native={}
    try:
        index=tool("index_repository",{"repo_path":str(corpus),"mode":"full","persistence":True},1800)
        assert index["status"]=="indexed",index
        project=index["project"]
        print("INDEX",corpus_id,json.dumps(index),flush=True)
        for q in spec["queries"]:
            args={"project":project,"query":q["query"],"format":"json","limit":12,"max_output_tokens":4096}
            if q.get("label"):args["label"]=q["label"]
            data=tool("search_graph",args)
            assert data["search_mode"]=="bm25",data
            rows=[dict(zip(data["cols"],r)) for r in data["rows"]]
            assert data["returned"]==len(rows)
            assert data["total_relation"] in ("eq","gte")
            assert data["has_more"]==(data["total"]>len(rows))
            native[q["id"]]={"rows":rows,"total":data["total"],"relation":data["total_relation"],
                            "saturated":data.get("candidate_window_saturated",False)}
    finally:
        subprocess.run([binary,"daemon","stop"],env=env,cwd=corpus,check=True,timeout=90)
    graph=cache/(project+".db")
    assert graph.is_file(),(graph,list(cache.rglob("*.db")))
    snap=out/"graph.db"
    subprocess.run([sys.executable,str(Path(__file__).with_name("freeze.py")),str(graph),str(snap)],check=True)
    def digest(path):
        with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
    info={"A":replay.A,"corpus":corpus_id,"corpus_sha":spec["sha"],"project":project,
          "dataset_sha256":digest(dataset),"snapshot_sha256":digest(snap),
          "binary_sha256":digest(binary),"sqlite":sqlite3.sqlite_version,"index":index,"queries":native}
    (out/"native.json").write_text(json.dumps(info,indent=2))
    print("FROZEN",corpus_id,info["snapshot_sha256"],len(native),flush=True)
