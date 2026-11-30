# K-position experiment — acceptance blocked by rank semantics

Baseline: d5e39e5a4838bbc6988dae487dbdb75fa914b64f. G: 2d4e67da0dd9eed400f6568798966c15cf11a417. Astra immutable driver: c1021957bafcc6f79239f9a159c9f9ecd0803c0b. No production files are modified.

Implement the plan's conservative exact declaration channel and bounded positional page merge for K=6 and K=10. Native A SQL is extracted via the existing research driver; the extra channel uses the same BM25 column weights, exact-name tiers and filters. No artificial rank values. The test fixture explicitly preserves the evidence of a failed acceptance gate.

Contract evidence: upstream src/mcp/mcp.c lines 4597–4615 describe lower scores as better and exact-name tiers; lines 4637–4640 ORDER BY rank,n.id. ACE src/adapters/codebase-memory-graph.ts lines 122–124 describes SQLite rank as lower-is-better and negates it for the candidate score interface. No reviewed authorization to change public score semantics. The new merge is an experiment, not a production patch.

Preliminary local synthetic check (system SQLite 3.46.1, SQL copied from A with macros expanded): 2105 functions and two exact Variable declarations. For direct identifier K=6 first seven ranks were approximately -10,-10,-10,-10,-30,-30,-10. K=10 misses the required original limit=6. Natural query K=6 also violated score order. Both K variants preserve baseline relative order and pagination in the synthetic tests. This is not a native E2E or actual corpus result. Reproduce with vendored SQLite on CI.

Run: python3 positioned_fixture.py /path/to/cbm /path/to/report.json

The provided plan explicitly gates C implementation on the score contract and relevance. Do not promote either candidate without a documented decision on rank semantics; do not make up ranks. Independently validate immutable snapshots and real corpora only as research evidence, not as justification for ignoring the contract.
