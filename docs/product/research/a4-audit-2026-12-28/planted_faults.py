"""Plants one small fault at a time (in memory only) and runs the tests beside it."""
import ast,copy,importlib.abc,importlib.util,os,random,sys,json,time,signal
from pathlib import Path
CMP={ast.Lt:ast.LtE,ast.LtE:ast.Lt,ast.Gt:ast.GtE,ast.GtE:ast.Gt,ast.Eq:ast.NotEq,ast.NotEq:ast.Eq,ast.In:ast.NotIn,ast.NotIn:ast.In,ast.Is:ast.IsNot,ast.IsNot:ast.Is}
def sites(tree):
    out=[]; deco={id(x) for n in ast.walk(tree) for d in getattr(n,'decorator_list',[]) for x in ast.walk(d)}
    for i,n in enumerate(ast.walk(tree)):
        if id(n) in deco: continue
        if isinstance(n,ast.Compare): out.append((i,'cmp'))
        elif isinstance(n,ast.BoolOp):
            out.append((i,'bool')); out+=[(i,f'drop{k}') for k in range(len(n.values))]
        elif isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.Not): out.append((i,'not'))
        elif isinstance(n,ast.Constant) and type(n.value) is bool: out.append((i,'flip'))
        elif isinstance(n,ast.Constant) and type(n.value) is int: out.append((i,'plus1'))
        elif isinstance(n,ast.BinOp) and isinstance(n.op,(ast.Add,ast.Sub)): out.append((i,'sign'))
        elif isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in('min','max'): out.append((i,'minmax'))
        elif isinstance(n,ast.If): out.append((i,'never'))
    return out
def mutate(src,i,k):
    t=ast.parse(src); n=list(ast.walk(t))[i]
    if k=='cmp': n.ops[0]=CMP[type(n.ops[0])]()
    elif k=='bool': n.op=ast.Or() if isinstance(n.op,ast.And) else ast.And()
    elif k.startswith('drop'): n.values.pop(int(k[4:]))
    elif k=='not': n.op=ast.UAdd() ; n.__class__=ast.Call; n.func=ast.Name('bool',ast.Load()); n.args=[n.operand]; n.keywords=[]
    elif k=='flip': n.value=not n.value
    elif k=='plus1': n.value+=1
    elif k=='sign': n.op=ast.Sub() if isinstance(n.op,ast.Add) else ast.Add()
    elif k=='minmax': n.func.id='max' if n.func.id=='min' else 'min'
    elif k=='never': n.test=ast.Constant(False)
    return ast.fix_missing_locations(t),n.lineno
class L(importlib.abc.MetaPathFinder,importlib.abc.Loader):
    def __init__(s,name,path,tree): s.n,s.p,s.t=name,path,tree
    def find_spec(s,name,path,target=None):
        return importlib.util.spec_from_file_location(name,s.p,loader=s) if name==s.n else None
    def create_module(s,spec): return None
    def exec_module(s,m): exec(compile(s.t,s.p,'exec'),m.__dict__)
def main():
    mod,limit,limit_s,only,*tests=sys.argv[1:]
    path=Path(mod.replace('.','/')+'.py').resolve(); src=path.read_text()
    ss=sites(ast.parse(src)); total=len(ss)
    if only!='-': ss=[tuple(x) for x in json.load(open(only))]
    else: random.Random(20261228).shuffle(ss); ss=ss[:int(limit)]
    import pytest,sqlalchemy.ext.asyncio,asyncpg,fastapi,pydantic,pytest_asyncio,redis,mcp,httpx2 # warm, no app code
    try: import google.genai
    except Exception: pass
    from _pytest.config import ExitCode
    lines=src.splitlines(); res=[]
    for num,(i,k) in enumerate([(None,None),*ss]):
        pid=os.fork()
        if pid==0:
            signal.alarm(int(limit_s)); fd=os.open(os.devnull,os.O_WRONLY); os.dup2(fd,1); os.dup2(fd,2)
            sys.path.insert(0,'.')
            if i is not None:
                t,_=mutate(src,i,k); sys.meta_path.insert(0,L(mod,str(path),t))
            code=pytest.main(['-x','-q','-p','no:cacheprovider',*tests]); os._exit(int(code))
        st=os.waitpid(pid,0)[1]; ok=os.WIFEXITED(st) and os.WEXITSTATUS(st)==0
        if i is None:
            assert ok,'baseline fails '+mod; continue
        if ok: res.append((i,k,mutate(src,i,k)[1]))
    n=len(ss); print(f"{mod}: {total} places, {n} tried, {n-len(res)} caught, {len(res)} missed")
    for i,k,l in sorted(res,key=lambda r:r[2]): print(f"   {l}: {k}: {lines[l-1].strip()[:110]}")
    json.dump([r[:2] for r in res],open(f"{os.path.dirname(os.path.abspath(__file__))}/{mod.split('.')[-2]}_{path.stem}.json",'w'))
main()
