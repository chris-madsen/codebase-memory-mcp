# CBM symbol discovery experiment

Use upstream d5e39e5a4838bbc6988dae487dbdb75fa914b64f (A) and fork 2d4e67da0dd9eed400f6568798966c15cf11a417 (G) in one local Git object database. Use dataset.json from Hybrid-RAG commit 9c3f227e3543fbe71f07a7f9672c11dcd4ef0e26. Check out each corpus at its dataset SHA and index once with native CBM in full mode. Stop writers. Use a SQLite backup, never an immutable connection to an active WAL database.

    python3 freeze.py graph.db frozen.db
    cc -shared -fPIC -O1 -DSQLITE_ENABLE_FTS5 -DSQLITE_DQS=0 -DSQLITE_THREADSAFE=1 cbm/vendored/sqlite3/sqlite3.c -lm -ldl -lpthread -o sqlite.so
    export LD_PRELOAD="$PWD/sqlite.so"
    /usr/bin/python3 -c 'import sqlite3; assert sqlite3.sqlite_version=="3.51.3"'
    /usr/bin/python3 replay.py cbm frozen.db dataset.json zod zod.json --repeats 3
    /usr/bin/python3 summary.py zod.json
    /usr/bin/python3 fixture.py cbm
    /usr/bin/python3 probe.py frozen.db 'validation OR regex OR py'

A and G compile their three SQL strings from the pinned native source. The driver supplies the equivalent bindings for the short ASCII dataset queries and replays the window choice. H is an experimental independent exact-name candidate channel with a retained FTS rowid membership test and native scoring weights. It is a rejected prototype. The driver does not implement the public response renderer or the native error path. Freeze hashes distinguish one indexing run from another. Do not interpret unjudged results as false positives. Rebuild only if the index schema, extraction or tokenization changes.

The proposed tool-description patch is an alternative API-contract solution against A. The legacy unlabelled natural-language request keeps its existing result under that proposal. The independent probe optimization removes only the ORDER BY in bm25_window_saturated. Review, test and submit them individually.
