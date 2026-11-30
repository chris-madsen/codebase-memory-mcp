"""Compare the native existence probes at the same threshold and accuracy."""
import argparse
import json
import pathlib
import random
import sqlite3
import statistics
import time

p=argparse.ArgumentParser()
p.add_argument('snapshot')
p.add_argument('match')
args=p.parse_args()
db=sqlite3.connect(pathlib.Path(args.snapshot).resolve().as_uri()+'?immutable=1&mode=ro',uri=True)
base='SELECT rowid FROM nodes_fts WHERE nodes_fts MATCH ? '
trials={'A':base+'ORDER BY bm25(nodes_fts), rowid LIMIT 1 OFFSET 2000','unordered':base+'LIMIT 1 OFFSET 2000'}
runs={k:[] for k in trials}
flags=set()
for sql in trials.values(): db.execute(sql,(args.match,)).fetchone()
rng=random.Random(3131)
for i in range(11):
    arms=list(trials)
    rng.shuffle(arms)
    for k in arms:
        start=time.perf_counter_ns()
        flags.add(db.execute(trials[k],(args.match,)).fetchone() is not None)
        runs[k].append((time.perf_counter_ns()-start)/1e6)
assert len(flags)==1
print(json.dumps({'match':args.match,'saturated':flags.pop(),'samples_ms':runs,'median_ms':{k:statistics.median(v) for k,v in runs.items()},'plans':{k:db.execute('explain query plan '+s,(args.match,)).fetchall() for k,s in trials.items()}},indent=2))
