import argparse, pathlib, json, html, shutil, os, re, collections
import yaml
P=pathlib.Path

def load(p):
    return yaml.safe_load(p.read_text(encoding='utf-8-sig'))
def inside(p,r):
    return p.resolve().is_relative_to(r.resolve())
def linked(p):
    return p.is_symlink() or getattr(p,'is_junction',lambda:False)() or bool(getattr(p.lstat(),'st_file_attributes',0)&1024)
def walk(root):
    for d, dirs, files in os.walk(root):
        dirs[:]=[x for x in dirs if not linked(P(d)/x)]
        yield P(d), files

def save(p,data):
    tmp=p.with_suffix('.tmp'); tmp.write_text(json.dumps(data,indent=2),encoding='utf-8'); os.replace(tmp,p)
def report(rows,p):
    cols=['status','id','version','source','destination','repository','notes']
    counts=collections.Counter(r['status'] for r in rows)
    esc=lambda x:html.escape(str(x))
    p.write_text('<!doctype html><meta charset=utf-8><title>Stash migration</title><style>body{font:14px system-ui;margin:24px}table{border-collapse:collapse;width:100%}td,th{padding:9px;border:1px solid #ccc;text-align:left;overflow-wrap:anywhere}tr:nth-child(even){background:#eee}</style><h1>Stash migration report</h1><p>'+esc(dict(counts))+'</p><table><tr>'+''.join('<th>'+c+'</th>' for c in cols)+'</tr>'+''.join('<tr>'+''.join('<td>'+esc(r.get(c,''))+'</td>' for c in cols)+'</tr>' for r in rows)+'</table>',encoding='utf-8')

def main():
    a=argparse.ArgumentParser(); a.add_argument('mode',choices=['audit','dry-run','migrate','rollback'],nargs='?',default='dry-run'); a.add_argument('--root',type=P,default=P.home()/'.stash'/'plugins'); a.add_argument('--sources',type=P,default=P(__file__).with_name('stash-package-sources.yml')); a.add_argument('--output',type=P,default=P.cwd()/'stash-migration-report'); a.add_argument('--confirm-stopped',action='store_true'); args=a.parse_args()
    root=args.root.resolve(); out=args.output.resolve(); journal=out/'rollback.json'
    if not root.is_dir() or inside(out,root): a.error('Root must exist; output must be outside root')
    out.mkdir(parents=True,exist_ok=True)
    if args.mode in ('migrate','rollback') and not args.confirm_stopped: a.error('Stop Stash and back up config and package directories, then use --confirm-stopped')
    if args.mode=='rollback':
        data=json.loads(journal.read_text()); assert data['root']==str(root), 'Wrong root'
        for m in reversed(data['moves']):
            s,d=P(m['source']),P(m['destination'])
            if not inside(s,root) or not inside(d,root): raise RuntimeError('Unsafe journal path')
            if s.exists() and not d.exists(): continue
            if s.exists() or not d.is_dir(): raise RuntimeError(f'Rollback conflict: {s} / {d}')
            s.parent.mkdir(parents=True,exist_ok=True); d.rename(s); print('Restored',s)
        print('Rollback complete; restore original config separately.'); return
    cfg=load(args.sources); sources={}
    for x in cfg['package_sources']:
        u=x['url']; lp=x.get('localpath') or ''; dest=root/lp
        if u in sources or P(lp).is_absolute() or not inside(dest,root): raise ValueError(f'Duplicate URL or unsafe path: {x}')
        sources[u]=dest
    dirs=list(walk(root)); manifests=[d for d,f in dirs if 'manifest' in f]; rows=[]
    for d in manifests:
        r=dict(source=str(d),status='ready',notes=''); rows.append(r)
        try:
            if linked(d/'manifest'): raise ValueError('Linked manifest')
            m=load(d/'manifest'); ident=m['id']; u=m['source_repository']; r.update(id=ident,version=m.get('version',''),repository=u)
            if not isinstance(ident,str) or ident in ('','.','..') or re.search(r'[/\\:]',ident): raise ValueError('Unsafe package ID')
            if u not in sources: r['status']='unmatched'; continue
            dest=sources[u]/ident; r['destination']=str(dest)
            if not inside(dest,root) or d==root or any(x!=d and (inside(x,d) or inside(d,x)) for x in manifests): raise ValueError('Unsafe or nested package directory')
            if d==dest: r['status']='already correct'; continue
            if dest.exists() or inside(dest,d) or inside(d,dest): r['status']='conflict'; continue
            if any(linked(x) for x in d.rglob('*')): raise ValueError('Package contains links or junctions')
            warnings=[]
            for f in d.rglob('*'):
                if f.is_file() and f.suffix.lower() in ('.py','.yml','.yaml','.json','.js','.ps1','.toml','.ini') and f.stat().st_size<2_000_000:
                    t=f.read_text(encoding='utf-8',errors='replace')
                    if re.search(r'(?i)([a-z]:[\\/]|/root/|/home/|/config/|\.stash[/\\])',t): warnings.append(str(f.relative_to(d)))
            r['notes']='Possible hardcoded paths: '+', '.join(warnings) if warnings else ''
        except Exception as e: r.update(status='error',notes=str(e))
    ids=collections.Counter(str(r.get('id','')).casefold() for r in rows if r.get('id'))
    destinations=collections.Counter(str(r.get('destination','')).casefold() for r in rows if r.get('destination'))
    for r in rows:
        if r['status']=='ready' and (ids[str(r['id']).casefold()]>1 or destinations[r['destination'].casefold()]>1): r.update(status='conflict',notes='Duplicate ID or destination')
    for d,files in dirs:
        if not any(inside(d,m) for m in manifests):
            for f in files: rows.append(dict(status='unmanaged',source=str(d/f),notes='No enclosing manifest; untouched'))
    report(rows,out/'report.html'); save(out/'inventory.json',rows)
    if args.mode=='migrate':
        if journal.exists(): raise RuntimeError('Existing rollback journal; choose a fresh --output directory')
        data=dict(root=str(root),moves=[]); save(journal,data)
        for r in rows:
            if r['status']!='ready': continue
            s,d=P(r['source']),P(r['destination'])
            if not s.is_dir() or d.exists() or not inside(d,root): raise RuntimeError('Filesystem changed; stopping')
            d.parent.mkdir(parents=True,exist_ok=True)
            data['moves'].append(dict(source=str(s),destination=str(d))); save(journal,data)
            s.rename(d); r['status']='migrated'; print('Moved',s,'->',d)
        report(rows,out/'report.html'); save(out/'inventory.json',rows)
    print(dict(collections.Counter(r['status'] for r in rows))); print('Report:',out/'report.html')
if __name__=='__main__': main()
