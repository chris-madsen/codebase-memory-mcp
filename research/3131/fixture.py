"""Differential tests on an adversarial, contentless FTS5 index."""
import collections
import pathlib
import sqlite3
import sys
import tempfile
import replay

def main():
    ref={a:replay.extract(sys.argv[1],sha) for a,sha in [('A',replay.A),('G',replay.G)]}
    with tempfile.TemporaryDirectory() as work:
        path=pathlib.Path(work)/'graph.db'
        db=sqlite3.connect(path)
        db.executescript("""
          CREATE TABLE nodes(id INTEGER PRIMARY KEY,project,label,name,qualified_name,file_path,start_line DEFAULT 1,end_line DEFAULT 1,properties DEFAULT '{}');
          CREATE INDEX idx_nodes_name ON nodes(project,name);
          CREATE VIRTUAL TABLE nodes_fts USING fts5(name,qualified_name,label,file_path,body,content='',tokenize='unicode61 remove_diacritics 2');
        """)
        def add(project,label,name,fil):
            qn=project+'.'+fil+'.'+name
            row=db.execute('insert into nodes(project,label,name,qualified_name,file_path) values (?,?,?,?,?)',(project,label,name,qn,fil)).lastrowid
            db.execute('insert into nodes_fts(rowid,name,qualified_name,label,file_path,body) values(?,?,?,?,?,?)',(row,name,qn,label,fil,''))
        marker='nativeScaleRefreshMarker'
        for i in range(2105):add('p','Function','crowd%04d'%i,'src/'+marker+'/crowd.ts')
        for f in ('src/settings.ts','src/second.ts'):add('p','Variable',marker,f)
        add('foreign','Variable',marker,'src/foreign.ts')
        for i in range(17):add('p','Variable','parse','src/group%02d/parse.ts'%i)
        add('p','Function','_parse','src/parse.ts')
        add('p','Variable','π','src/special.ts')
        add('p','Function','readSettings','src/settings/reader.ts')
        for i in range(16):add('p','Variable','settings','src/model%02d/defaults.ts'%i)
        db.commit()
        db.close()
        db=sqlite3.connect(path.as_uri()+'?immutable=1&mode=ro',uri=True)
        for raw in [marker,'Find '+marker+' in src/settings.ts.','Find _parse in parse.ts','Find parse in src/group16/parse.ts','Which function reads `settings`?', 'π']:
            q={'query':raw}
            if raw=='π':
                print('Unicode whole-name bypasses native ASCII BM25 tokenizer; verify via native structured search.')
                continue
            for arm in ['A','G','H']:
                def call(limit,offset):
                    return replay.hybrid(db,ref['A'],'p',q,limit,offset) if arm=='H' else replay.native(db,ref[arm],arm,'p',q,limit,offset)
                rows,total,sat=call(10,0)
                assert all(r[3].startswith('p.') for r in rows)
                assert rows==call(5,0)[0]+call(5,5)[0]
                hits=[r[4] for r in rows if r[2]==marker]
                if marker in raw:
                    if arm=='A': assert not hits
                    elif arm=='H' or raw==marker: assert sorted(hits)==['src/second.ts','src/settings.ts']
                print(raw,arm,'total',total,'saturated',sat,'hits',hits,'first',rows[0][4] if rows else None,'callable_count',sum(r[1]=='Function' for r in rows),'target16',any(r[4]=='src/group16/parse.ts' for r in rows))
if __name__=='__main__':main()
