"""Create a self-contained read-only experiment snapshot with SQLite online backup."""
import hashlib
import pathlib
import sqlite3
import sys

source,target=map(pathlib.Path,sys.argv[1:])
if target.exists(): raise FileExistsError(target)
with sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True) as reader, sqlite3.connect(target) as writer:
    reader.backup(writer)
    writer.execute('PRAGMA journal_mode=DELETE')
    assert writer.execute('PRAGMA quick_check').fetchone()==('ok',)
target.chmod(0o444)
with target.open('rb') as f: print(hashlib.file_digest(f,'sha256').hexdigest(),target,flush=True)
