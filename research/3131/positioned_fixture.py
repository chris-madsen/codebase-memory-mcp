"""Native-source SQL adversarial checks. Red acceptance is expected for K.
Use the same vendored SQLite as the pinned CBM build for authoritative replay.
"""
import itertools
import json
import pathlib
import random
import sqlite3
import sys
import tempfile
import replay
import positioned as k

def main():
    source=replay.extract(sys.argv[1],replay.A)
    print("SQLITE_VERSION",sqlite3.sqlite_version,flush=True)
    records=[]
    with tempfile.TemporaryDirectory() as work:
        path=pathlib.Path(work)/"graph.db"
        db=sqlite3.connect(path)
        db.executescript("""
        CREATE TABLE nodes(id INTEGER PRIMARY KEY,project,label,name,qualified_name,file_path,start_line DEFAULT 1,end_line DEFAULT 1,properties DEFAULT '{}');
        CREATE INDEX idx_nodes_name ON nodes(project,name);
        CREATE VIRTUAL TABLE nodes_fts USING fts5(name,qualified_name,label,file_path,body,content='',tokenize='unicode61 remove_diacritics 2');
        """)
        def add(project,label,name,file,props="{}"):
            qn=project+"."+file+"."+name
            row=db.execute("INSERT INTO nodes(project,label,name,qualified_name,file_path,properties) VALUES (?,?,?,?,?,?)",(project,label,name,qn,file,props)).lastrowid
            db.execute("INSERT INTO nodes_fts(rowid,name,qualified_name,label,file_path,body) VALUES(?,?,?,?,?,?)",(row,name,qn,label,file,""))
        marker="nativeScaleRefreshMarker"
        for i in range(2105):
            add("p","Function",f"crowd{i:04d}","src/"+marker+"/crowd.ts")
        for file in ("src/settings.ts","src/second.ts"):
            add("p","Variable",marker,file,'{"kind":"constant","obj_key":"x/y/ns/obj"}')
        add("foreign","Variable",marker,"src/foreign.ts")
        add("p","Variable","parse","src/parse.ts")
        add("p","Function","_parse","src/parse.ts")
        add("p","Variable","settings","src/settings.ts")
        add("p","Function","readSettings","src/settings/reader.ts")
        for i in range(3):
            add("p","Variable","ambig",f"src/{i}/ambig.ts")
        for f in ("a/common.ts","b/common.ts"):
            add("p","Variable","same",f)
        add("p","Variable","one","lib/multi.part-name.ts")
        add("p","Variable","café","lib/café.ts")
        add("p","Variable","other","lib/multi.part-name.ts")
        db.commit()
        db.close()
        db=sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)
        db.execute("PRAGMA query_only=ON")
        check_count=0
        def check(expr,msg):
            nonlocal check_count
            assert expr,msg
            check_count+=1
        queries=[
          ({"query":marker},2),
          ({"query":f"Find {marker} in src/settings.ts."},2),
          ({"query":"Find _parse in parse.ts"},0),
          ({"query":"Which function reads "+chr(96)+"settings"+chr(96)+"?"},0),
          ({"query":"Which function reads settings in src/settings.ts?"},1),
          ({"query":"ambig"},0),
          ({"query":"Find same in common.ts"},0),
          ({"query":"Find same in a/common.ts"},2),
          ({"query":"Find one in lib/multi.part-name.ts."},1),
          ({"query":"Find one other in lib/multi.part-name.ts"},0),
          ({"query":"Find café in lib/café.ts"},0),
          ({"query":marker,"label":"Variable"},0),
          ({"query":marker,"file_like":"%src/settings.ts%"},1),
          ({"query":marker,"kind_filter":"constant","ns":"ns"},2),
          ({"query":marker,"kind_filter":"not-constant"},0),
        ]
        for q,expected in queries:
            a,total,sat=replay.native(db,source,"A","p",q,limit=20)
            # Verify driver factoring against Astra's original A replay.
            base,t,s,match,_=k.baseline(db,source,"p",q)
            check((base(20,0),t,s)==(a,total,sat),"baseline parity")
            check(not k.rank_inversions(a),"native A score ordering")
            for K in (6,10):
                out,n,s,trace=k.position(db,source,"p",q,K,20)
                extras=trace["extras"]
                check(len(extras)==expected,(q,trace))
                check(n==total+expected,"count")
                check(s==sat,"saturation")
                check(all(r[3].startswith("p.") for r in out),"project isolation")
                check([r for r in out if r not in extras]==a[:len(out)-sum(r in extras for r in out)],"relative order")
                # Test the actual bounded page mapping on a fixed baseline.
                for size in (1,3,6,10):
                    merged=[r for off in range(0,20,size) for r in k.merge_page(base,total,extras,K,min(size,20-off),off)]
                    check(merged==out,("pagination",size))
                check(k.merge_page(base,total,extras,K,4,n+1)==[],"out-of-range page")
                hits=sum(r in extras for r in out[:6])
                inversions=k.rank_inversions(out)
                records.append({"query":q,"K":K,"extras":[r[4] for r in extras],"top6_extras":hits,
                                "total":n,"saturated":s,"rank_inversions":inversions,"trace":trace["trace"]})
                if expected==0:
                    check(out==a,"no-op or label equivalence")
        # Exhaustive page arithmetic over small lengths and offsets; no FTS cost.
        for n,m,K in itertools.product(range(15),range(3),(6,10)):
            b=list(range(n));e=list(range(100,100+m));p=min(n,K-m)
            expected=b[:p]+e+b[p:]
            for off,size in itertools.product(range(n+m+3),(1,3,6,10)):
                check(k.merge_page(lambda l,o:b[o:o+l],n,e,K,size,off)==expected[off:off+size],"algebra")
        direct=[r for r in records if r["query"]=={"query":marker}]
        natural=[r for r in records if r["query"]=={"query":f"Find {marker} in src/settings.ts."}]
        check(all(r["top6_extras"]==(2 if r["K"]==6 else 0) for r in direct+natural),"original top6")
        check(all(r["rank_inversions"] for r in direct),"rank counterexample in both K variants")
        print("EXTRA_QUERY_PLAN",db.execute("EXPLAIN QUERY PLAN "+k.EXTRA,("p",marker,marker,marker,None,None,None)).fetchall())
        # Separate, minimal consumer-intent counterexample: all six functions
        # are baseline results. The sixth is the known target of the task.
        # A positional insertion of the unrelated declaration pushes it out.
        consumer=sqlite3.connect(":memory:")
        consumer.executescript("""
        CREATE TABLE nodes(id INTEGER PRIMARY KEY,project,label,name,qualified_name,file_path,start_line DEFAULT 1,end_line DEFAULT 1,properties DEFAULT '{}');
        CREATE INDEX idx_nodes_name ON nodes(project,name);
        CREATE VIRTUAL TABLE nodes_fts USING fts5(name,qualified_name,label,file_path,body,content='');
        """)
        for i in range(7):
            label="Function" if i<6 else "Variable"
            name="readSettings" if i<6 else "settings"
            qn=f"p.module{i}.{name}"
            row=consumer.execute("INSERT INTO nodes(project,label,name,qualified_name,file_path) VALUES (?,?,?,?,?)",
                                 ("p",label,name,qn,"src/settings.ts")).lastrowid
            consumer.execute("INSERT INTO nodes_fts(rowid,name,qualified_name,label,file_path,body) VALUES(?,?,?,?,?,?)",
                             (row,name,qn,label,"src/settings.ts","reads settings" if i<6 else ""))
        consumer.commit()
        q={"query":"Which function reads settings in src/settings.ts?"}
        b,total,sat=replay.native(consumer,source,"A","p",q)
        check(total==6 and len(b)==6,"six ordinary function candidates")
        target=b[5][3]
        a6=k.position(consumer,source,"p",q,6,6)[0]
        a10=k.position(consumer,source,"p",q,10,6)[0]
        check(target not in [r[3] for r in a6] and target in [r[3] for r in a10],
              "consumer recall@6 counterexample")
        print("CONSUMER_TOP6_REGRESSION",json.dumps({"query":q["query"],"target":target,
              "A":[r[3] for r in b],"K6":[r[3] for r in a6],"K10":[r[3] for r in a10]}),flush=True)

        print("FIXTURE_ASSERTIONS",check_count,flush=True)
        print("POSITIONED_ACCEPTANCE",json.dumps({"accepted":False,"reason":"existing published rank order violated","records":records}),flush=True)
        if len(sys.argv)>2:
            pathlib.Path(sys.argv[2]).write_text(json.dumps({"sqlite":sqlite3.sqlite_version,"assertions":check_count,"records":records,"accepted":False},indent=2))
if __name__=="__main__":
    main()
