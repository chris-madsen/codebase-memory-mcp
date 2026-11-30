from pathlib import Path
import concurrent.futures,shlex,subprocess
root=Path.cwd(); log=(root/'build.log').read_text().replace('\\\n',' ')
cmd=next(shlex.split(l) for l in log.splitlines() if l.startswith('gcc ') and ' -o build/c/codebase-memory-mcp ' in l)
end=cmd.index('-o');flags=cmd[:end]+['-O0'];args=cmd[end+2:]
def obj(src):
 out=root/'lab/obj'/(src.replace('/','_')+'.o')
 subprocess.run(flags+['-c',str(root/'study/native_probe.c') if src=='src/main.c' else src,'-o',str(out)],cwd=root/'cbm',check=True)
 return str(out)
(root/'lab/obj').mkdir(exist_ok=True)
with concurrent.futures.ThreadPoolExecutor(5) as pool:
 files=[v for v in args if v.endswith('.c')]
 mapping=dict(zip(files,pool.map(obj,files)))
subprocess.run(flags+['-o',str(root/'lab/native-probe')]+[mapping.get(v,v) for v in args],cwd=root/'cbm',check=True)
