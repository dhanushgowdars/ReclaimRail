import ast,os,sys,collections
root='.'
mods={}
for d,_,fs in os.walk('app'):
    for f in fs:
        if f.endswith('.py'):
            p=os.path.join(d,f); m=p[:-3].replace('/','.')
            if m.endswith('.__init__'): m=m[:-9]
            mods[m]=p
def deps(p,m):
    out=set()
    t=ast.parse(open(p).read())
    pk=m if p.endswith('__init__.py') else m.rsplit('.',1)[0]
    for n in ast.walk(t):
        if isinstance(n,ast.Import):
            for a in n.names: out.add(a.name)
        elif isinstance(n,ast.ImportFrom):
            b=n.module or ''
            if n.level:
                base=pk.split('.')[:len(pk.split('.'))-n.level+1]; b='.'.join(base+([b] if b else []))
            out.add(b)
            for a in n.names: out.add(b+'.'+a.name)
    r=set()
    for o in out:
        if o in mods: r.add(o)
    return r
g={m:deps(p,m) for m,p in mods.items()}
def reach(starts,stop=()):
    seen=set();st=list(starts)
    while st:
        x=st.pop()
        if x in seen or any(x.startswith(s) for s in stop): continue
        seen.add(x); st+=g.get(x,())
        # parents
        while '.' in x:
            x=x.rsplit('.',1)[0]
            if x in mods and x not in seen: st.append(x)
    return seen
starts=['app.main','app.webhook_main']+[m for m in mods if m.startswith('app.workers.')]
R=reach(starts)
un=sorted(m for m in mods if m not in R)
print(len(mods),len(R))
for m in un: print(m)
