"""Run the unchanged retrieval assertions and the alternative structured contract."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess

binary,fixture_path=map(Path,sys.argv[1:])
spec=importlib.util.spec_from_file_location('fixture',fixture_path)
fixture=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
with tempfile.TemporaryDirectory(prefix='cbm-contract-') as work:
    root=Path(work)
    repo=root/'large'
    fixture.fixture(repo,True)
    cache,runtime=root/'cache',root/'runtime'
    cache.mkdir(mode=0o700)
    runtime.mkdir(mode=0o700)
    env=dict(os.environ,CBM_CACHE_DIR=str(cache),CBM_RUNTIME_DIR=str(runtime),CBM_ALLOWED_ROOT=work)
    try:
        indexed=fixture.call(env,'index_repository',dict(repo_path=str(repo),mode='full',persistence=False))
        assert indexed['status']=='indexed'
        proj=indexed['project']
        def search(**kwargs):
            return fixture.call(env,'search_graph',dict(project=proj,format='json',**kwargs))
        direct=search(query=fixture.MARKER,limit=6)
        raw=search(query='Find '+fixture.MARKER+' in src/settings.ts.',limit=6)
        for page in (direct,raw):
            assert not any(row['label']=='Variable' for row in fixture.result_rows(page))
        hits=set()
        for offset in range(3):
            page=search(name_pattern='^'+fixture.MARKER+'$',offset=offset,limit=1)
            assert page['total']==3
            for group in page['groups']:
                for vals in group['rows']:
                    row=dict(zip(page['cols'],vals))
                    assert row['name']==fixture.MARKER
                    if row['label']=='Variable': hits.add(group['file'])
        assert hits=={'src/settings.ts','src/second.ts'}
        print('PASS: structural contract; legacy unlabelled BM25 still misses both declarations.')
    finally:
        subprocess.run([binary,'daemon','stop'],env=env,check=True)
