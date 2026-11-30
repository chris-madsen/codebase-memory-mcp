# State-of-the-art screening, issue #3131

References:
- GitHub Blackbird: https://github.blog/engineering/a-brief-history-of-code-search-at-github/
- Zoekt ranking and source: https://github.com/sourcegraph/zoekt/blob/main/doc/design.md and https://github.com/sourcegraph/zoekt/blob/main/index/score.go
- LLVM clangd signal evaluation: https://github.com/llvm/llvm-project/blob/main/clang-tools-extra/clangd/Quality.cpp
- Lucene DisMax: https://lucene.apache.org/core/8_6_0/core/org/apache/lucene/search/DisjunctionMaxQuery.html
- Elastic exact term: https://www.elastic.co/docs/reference/query-languages/query-dsl/query-dsl-term-query
- FTS5 column weights and auxiliary functions: https://sqlite.org/fts5.html
- Robertson & Zaragoza, BM25 and Beyond: https://doi.org/10.1561/1500000019
- RRF: https://doi.org/10.1145/1571941.1572114 ; limitations: https://arxiv.org/abs/2210.11934
- Vespa phased ranking: https://docs.vespa.ai/en/ranking/phased-ranking.html
- Sourcegraph symbol search: https://sourcegraph.com/docs/code-search/features

Do not claim these systems implement CBM's exact contract. GitHub/Sourcegraph/clangd distinguish symbol lookup from free text and use additional relevance signals. FTS5 is sufficient for an experiment without a new dependency.

A is the original native query, verified against frozen native reference. U merges exact-name candidates with A using the original numeric score. D uses max relevance (min negative rank) of full-query and exact-name clause, with existing A ranking policy and DisMax tie=0. W uses native FTS5 column weights with a predeclared diagnostic name/path contrast (4.0 vs 0.25), not full BM25F nor a calibrated optimal ranker. R uses RRF k=60 over A and the exact channel; its rank is negative reciprocal score, NOT native BM25, so it requires a public semantics decision. All use one common candidate channel: indexed case-sensitive exact name, all non-container labels, FTS membership and native filters, dedupe by id; no >2 quota, safety cap 2000 with conservative bypass. Whole identifiers or name+file evidence use Astra's prototype parser; that remains a heuristic and not an intent classifier. The exact channel must be evaluated separately. Queries with explicit labels remain A. No fixed output positions. No production modification.

Reuses immutable native graph artifacts and SQLite 3.51.3 from run 46478872702 at 98f93d73dc3e80f17ad984ae2b63ab3477c2c50f. No native recompilation or re-indexing. Full dataset is development screening only; not a new independent holdout. One screening pass records query regressions and diagnostic phase timing, not a paired latency benchmark. If a candidate passes, test adversarial consumer-intent queries and independent holdout before full native validation. If no candidate passes, do not tune weights on these queries until green; investigate the query contract and evidence semantics instead.

Important: RRF equal weights with disjoint lists give the first result of each list equal score even if one lane is irrelevant; a perfect score transform cannot resolve missing intent. Structured name_pattern already passes both declaration lookups with label unknown, but is not equivalent to the required legacy free-text call. A change to that contract requires owner/maintainer agreement.
