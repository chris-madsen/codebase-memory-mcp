"""Run the competing scorers on original native marker and adversarial graphs."""
import json
import pathlib
import sqlite3
import sys
import replay
import sota_replay as s

repo,marker_dir,out=map(pathlib.Path,sys.argv[1:])
out.mkdir(parents=True,exist_ok=True)
source=replay.extract(str(repo),replay.A)
native=json.loads((marker_dir/"native-marker.json").read_text())
graph=marker_dir/"marker.db"
assert native["A"]==replay.A and native["snapshot_sha256"]==s.digest(graph)
assert native["sqlite"]==sqlite3.sqlite_version
db=sqlite3.connect(graph.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
db.execute("PRAGMA query_only=ON")
project=native["project"]
results=[]
for item in native["queries"]:
    q=item["query"]
    arms,total,sat,trace=s.run(db,source,project,q)
    target={r[0] for r in db.execute("SELECT id FROM nodes WHERE project=? AND name=? AND label='Variable'",(project,"nativeScaleRefreshMarker"))}
    assert len(target)==2
    assert s.canonical(arms["A"][:10])==item["arms"]["A"]["record"]["rows"]
    report={a:{"top6_hits":len(target & {r[0] for r in rows[:6]}),"top10_hits":len(target & {r[0] for r in rows[:10]}),
               "top6":[[r[1],r[4],r[7]] for r in rows[:6]]} for a,rows in arms.items()}
    assert report["A"]["top6_hits"]==0 and sat
    results.append({"case":"native-marker","query":q,"arms":report,"trace":trace})
    print("SOTA_NATIVE_MARKER",json.dumps(results[-1]),flush=True)
db.close()
assert native["snapshot_sha256"]==s.digest(graph)
db=sqlite3.connect(":memory:")
db.executescript("""
CREATE TABLE nodes(id INTEGER PRIMARY KEY,project,label,name,qualified_name,file_path,start_line DEFAULT 1,end_line DEFAULT 1,properties DEFAULT '{}');
CREATE INDEX idx_nodes_name ON nodes(project,name);
CREATE VIRTUAL TABLE nodes_fts USING fts5(name,qualified_name,label,file_path,body,content='');
""")
def add(project,label,name,file,qn,body=""):
    row=db.execute("INSERT INTO nodes(project,label,name,qualified_name,file_path) VALUES(?,?,?,?,?)",(project,label,name,qn,file)).lastrowid
    db.execute("INSERT INTO nodes_fts(rowid,name,qualified_name,label,file_path,body) VALUES(?,?,?,?,?,?)",(row,name,qn,label,file,body))
for i in range(6):
    add("p","Function","readSettings","src/settings.ts",f"p.module{i}.readSettings","reads settings")
add("p","Variable","settings","src/settings.ts","p.settings.settings")
add("foreign","Variable","settings","src/settings.ts","foreign.settings.settings")
db.commit()
q={"query":"Which function reads settings in src/settings.ts?"}
arms,total,sat,trace=s.run(db,source,"p",q)
assert total==6
target=arms["A"][5][3]
report={a:{"known_consumer_in_top6":target in {r[3] for r in rows[:6]},"top6":[[r[3],r[7]] for r in rows[:6]]} for a,rows in arms.items()}
assert all(r[3].startswith("p.") for rows in arms.values() for r in rows)
results.append({"case":"consumer","query":q,"known_consumer":target,"arms":report,"trace":trace})
print("SOTA_CONSUMER",json.dumps(results[-1]),flush=True)
# Tests compare actual candidates without manufacturing a relevant result.
for q in ({"query":"settings","label":"Variable"},{"query":"Find settings in src/settings.ts","file_like":"%not-present%"},{"query":"Which function reads "+chr(96)+"settings"+chr(96)+"?"}):
    arms,total,sat,trace=s.run(db,source,"p",q)
    assert all(rows==arms["A"] for rows in arms.values()),q
print("SOTA_ADVERSARIAL_CONTROLS_PASS",flush=True)
(out/"sota-fixture.json").write_text(json.dumps(results,indent=2))
