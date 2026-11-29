"""Create a synthetic persisted failure only in a named, isolated UI-test directory."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.service import Service
from app.store import Store,uid,now
from app.security import protect

root=Path(__file__).resolve().parent.parent
folder=Path(sys.argv[1]).resolve()
if folder.parent!=root/'work' or not folder.name.startswith(('v14-exe-','v14-dev-','v15-exe-','v15-dev-','v16-exe-','v16-dev-','v17-exe-','v17-dev-','v18-exe-','v18-dev-')) or not folder.is_dir():raise ValueError('UI fixture requires an existing isolated test directory')
svc=Service(Store(folder));owner=next(u for u in svc.users() if u['name']=='ui-owner');account=svc.accounts(svc.current_user(owner['id']))
with svc.store.lock,svc.store.connect() as db:
    scope=db.execute("SELECT id FROM records WHERE kind='account' ORDER BY created_at LIMIT 1").fetchone()[0]
    source=svc.store.put('source',{'author_name':'事件界面合成测试','author_id':'fixture-'+uid(),'external_id':uid(),
        'source_type':'主动咨询记录','content_text':'PRIVATE_EVENT_BODY 软件安装方式咨询','collection_basis':'本机界面纯合成测试资料','collected_at':now()},scope,db=db)
    svc.store.event('source.ingested.v1',source['id'],db=db)
    event=db.execute('SELECT * FROM events WHERE aggregate_id=?',(source['id'],)).fetchone();stamp=now()
    db.execute("UPDATE events SET status='FAILED' WHERE id=?",(event['id'],))
    db.execute('INSERT INTO event_meta VALUES (?,?,?,?,?,?,?)',(event['id'],uid(),1,'PROCESSING_ERROR',protect(json.dumps({'record_version':source['version']})),stamp,''))
    db.execute('INSERT INTO event_runs VALUES (?,?,?,?,?,?,?,?)',(uid(),event['id'],scope,1,'FAILED','PROCESSING_ERROR',stamp,stamp))
print(json.dumps({'id':event['id'],'source_id':source['id'],'account_id':scope}))
