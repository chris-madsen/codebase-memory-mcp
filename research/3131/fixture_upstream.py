#!/usr/bin/env python3
"""Production-binary RED/GREEN probe; no fake search rows or agent runtime."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

BINARY = str(Path(sys.argv[1]).resolve())
MARKER = "nativeScaleRefreshMarker"
MISSING = 42

def command(args, env, timeout=240):
    p = subprocess.run(args, env=env, text=True, capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{args[1:3]} exited {p.returncode}: {p.stderr[-3000:]}")
    return p.stdout

def call(env, tool, args):
    start = time.monotonic()
    data = json.loads(command([BINARY, "cli", tool, json.dumps(args)], env))
    if "content" in data:
        assert not data.get("isError"), data
        data = data.get("structuredContent") or json.loads(data["content"][0]["text"])
    assert isinstance(data, dict) and "error" not in data, data
    print(json.dumps({"tool": tool, "ms": round((time.monotonic()-start)*1000),
                      "total": data.get("total"), "returned": data.get("returned"),
                      "total_relation": data.get("total_relation")}), flush=True)
    return data

def fixture(root, crowd):
    (root / "src").mkdir(parents=True)
    (root / "src/settings.ts").write_text("export const nativeScaleRefreshMarker = 913;\nexport function nativeScaleFreshCallable() { return 914; }\n")
    (root / "src/second.ts").write_text("export const nativeScaleRefreshMarker = 915;\n")
    (root / "src/nativeScaleRefreshMarkerNoise.ts").write_text("export const otherUnrelatedFlag = 17;\nexport function noiseFunction() { return 18; }\n")
    if crowd:
        p = root / "src" / MARKER
        p.mkdir()
        (p / "crowd.ts").write_text("".join(f"export function crowd{i:04d}() {{ return {i}; }}\n" for i in range(2105)))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=CBM fixture",
                    "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture"], check=True)

def result_rows(data, offset=0):
    assert data.get("search_mode") == "bm25", data
    rows = [dict(zip(data["cols"], row)) for row in data["rows"]]
    assert data["returned"] == data["count"] == len(rows), data
    assert data["total"] >= offset + len(rows), data
    assert data["total_relation"] in ("eq", "gte"), data
    assert data["has_more"] == (data["total"] > offset + len(rows)), data
    if data["has_more"]:
        assert data["next_offset"] == offset + len(rows), data
    assert len({r["qn"] for r in rows}) == len(rows), data
    return rows

def run(env, root, crowd):
    fixture(root, crowd)
    indexed = call(env, "index_repository", {"repo_path": str(root), "mode": "full", "persistence": False})
    assert indexed.get("status") == "indexed", indexed
    project = indexed["project"]
    expected = {}
    for path in ["src/settings.ts", "src/second.ts"]:
        outline = call(env, "get_file_outline", {"project": project, "file_path": path, "format": "json"})
        rows = [dict(zip(outline["cols"], row)) for row in outline["rows"]]
        matches = [r for r in rows if r["name"] == MARKER and r["label"] == "Variable"]
        assert len(matches) == 1, outline
        expected[matches[0]["qn"]] = path

    def search(query, **extra):
        return call(env, "search_graph", {"project": project, "query": query, "format": "json", "limit": 6, **extra})

    # Positive control: the native node exists and explicit label search works.
    explicit = result_rows(search(MARKER, label="Variable", limit=20))
    assert set(expected) <= {r["qn"] for r in explicit}, explicit
    for qn, path in expected.items():
        snippet = call(env, "get_code_snippet", {"project": project, "qualified_name": qn, "source_mode": "full", "format": "json"})
        assert snippet["label"] == "Variable" and snippet["qualified_name"] == qn, snippet
        assert snippet["file_path"].endswith(path), snippet
        assert snippet["start_line"] == 1 and snippet["end_line"] == 1, snippet
        assert snippet["source"].strip() == (root / path).read_text().splitlines()[0], snippet

    # Same assertion on both source builds. No filename or query echo can count as a hit.
    natural = search(f"Find {MARKER} in src/settings.ts.")
    direct = search(MARKER)
    for result in (natural, direct):
        rows = result_rows(result)
        for row in rows:
            assert row["label"] not in ("File", "Folder", "Project"), row
            if row["label"] == "Variable":
                assert row["qn"] in expected, row
    delivered = {r["qn"] for r in result_rows(natural)} & set(expected)
    direct_delivered = {r["qn"] for r in result_rows(direct)} & set(expected)
    assert delivered <= set(expected)
    print(json.dumps({"corpus": root.name, "expected": expected,
                      "natural_variable_hits": sorted(delivered),
                      "direct_variable_hits": sorted(direct_delivered),
                      "direct": direct, "natural": natural}), flush=True)

    # Negative controls and ordinary function discovery.
    for query in ("nativeScaleRefresh", MARKER.lower(), "nonexistentZxqVariableName"):
        rows = result_rows(search(query))
        assert not any(r["label"] == "Variable" for r in rows), (query, rows)
    normal = result_rows(search("nativeScaleFreshCallable"))
    assert any(r["label"] in ("Function", "Method") and
               r["qn"].endswith(".nativeScaleFreshCallable") for r in normal), normal
    if not crowd:
        full = result_rows(search(MARKER, limit=100))
        paged = []
        off = 0
        while True:
            page = search(MARKER, limit=1, offset=off)
            page_rows = result_rows(page, off)
            paged.extend(page_rows)
            if not page["has_more"]:
                break
            off = page["next_offset"]
            assert off <= 100
        assert [r["qn"] for r in full] == [r["qn"] for r in paged], (full, paged)
    else:
        # Distinguish an actual saturated baseline from a tiny synthetic success.
        assert direct["total"] >= 1900, direct
        assert (direct["total_relation"] == "gte" and direct.get("candidate_window_saturated")) or (
            direct["total_relation"] == "eq" and direct["total"] >= 2105), direct
    return delivered == set(expected) and direct_delivered == set(expected)

def main():
    with tempfile.TemporaryDirectory(prefix="cbm-variable-e2e-") as directory:
        root = Path(directory)
        cache = root / "cache"
        runtime = root / "runtime"
        cache.mkdir(mode=0o700)
        runtime.mkdir(mode=0o700)
        env = dict(os.environ, CBM_CACHE_DIR=str(cache), CBM_RUNTIME_DIR=str(runtime),
                   CBM_ALLOWED_ROOT=str(root))
        try:
            print(command([BINARY, "--version"], env), flush=True)
            small = run(env, root / "small", False)
            large = run(env, root / "large", True)
        finally:
            subprocess.run([BINARY, "daemon", "stop"], env=env, timeout=90, check=False)
        if not (small and large):
            print("RED: native unlabelled search did not return both exact Variable nodes; positive and negative controls passed", flush=True)
            return MISSING
        print("GREEN: native index, unlabelled BM25, exact source snippets, pagination and saturated-corpus controls passed", flush=True)
        return 0

if __name__ == "__main__":
    sys.exit(main())
