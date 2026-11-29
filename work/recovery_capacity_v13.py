"""Large, real encrypted restore via authenticated HTTP, using only named synthetic fixtures."""
import ctypes
from ctypes import wintypes
from contextlib import closing
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
root=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(root))
from app import VERSION
from app.store import Store,uid,now
from app.service import Service
from app.server import LocalServer
from app.security import protect
from tests.mfa_client import complete_login
from tests.run_checks import source_digest

class Memory(ctypes.Structure):
    _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(key,ctypes.c_size_t) for key in
      ('peak_working','working','peak_paged','paged','peak_nonpaged','nonpaged','pagefile','peak_pagefile','private')]
def memory():
    value=Memory();value.cb=ctypes.sizeof(value)
    kernel=ctypes.WinDLL('kernel32');kernel.GetCurrentProcess.restype=wintypes.HANDLE
    query=ctypes.WinDLL('psapi').GetProcessMemoryInfo;query.argtypes=[wintypes.HANDLE,ctypes.POINTER(Memory),wintypes.DWORD];query.restype=wintypes.BOOL
    if not query(kernel.GetCurrentProcess(),ctypes.byref(value),value.cb):raise OSError('Memory measurement failed')
    return {'peak_working_bytes':value.peak_working,'working_bytes':value.working,'private_bytes':value.private}

folder=root/'work/recovery-v13-data';base=root/'work/capacity-v05-data/workbench.sqlite3'
if not base.is_file():raise ValueError('The named synthetic capacity fixture is required')
folder.mkdir(exist_ok=True)
if not (folder/'workbench.sqlite3').exists():
    with closing(sqlite3.connect(base.as_uri()+'?mode=ro',uri=True)) as source,closing(sqlite3.connect(folder/'workbench.sqlite3')) as destination:source.backup(destination)
svc=Service(Store(folder));owner=next(u for u in svc.users() if u['name']=='capacity-owner');owner=svc.current_user(owner['id']);password='capacity-test-password'
accounts=svc.list(owner,'account');account=accounts[0]
with svc.store.connect() as db:
    extras=db.execute("SELECT count(*) FROM records WHERE kind='source' AND id IN (SELECT record_id FROM dedup WHERE key LIKE 'restore-fixture:%')").fetchone()[0]
    for i in range(extras,1000):
        source=svc.store.put('source',{'content_text':'大容量恢复合成材料'*900,'collection_basis':'纯合成容量与恢复测试','source_type':'主动咨询记录','external_id':'restore-'+str(i)},account['id'],db=db)
        db.execute('INSERT INTO dedup VALUES (?,?)',('restore-fixture:'+str(i),source['id']))
    existing=db.execute("SELECT count(*) FROM events WHERE type='source.ingested.v1'").fetchone()[0]
    cursor=db.execute("SELECT id,version FROM records WHERE kind='source' ORDER BY id LIMIT ? OFFSET ?",(max(0,100000-existing),existing))
    # Persist completed event metadata too; a data-only fixture would miss restore costs.
    for row in cursor:
        event=uid();db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',(event,'source.ingested.v1',row['id'],'DONE',now(),protect('{}')))
        db.execute('INSERT INTO event_meta VALUES (?,?,?,?,?,?,?)',(event,uid(),1,'DONE',protect(json.dumps({'record_version':row['version']})),now(),''))
print(json.dumps({'seeded':True,'database_bytes':svc.store.path.stat().st_size,'memory':memory()}),flush=True)
name='recovery-care-'+uid()[:8];care=svc.create_user({'name':name,'password':password,'role':'客服','accounts':[account['id']]},owner)
conv=svc.save(owner,'conversation',{'account_id':account['id'],'name':'合成恢复分派','identity':'restore-subject','question':'软件恢复资料','basis':'纯合成验证'})
with svc.store.connect() as db:assignment=svc.assignments.info(conv,db)
svc.assignments.assign(owner,{'conversation_id':conv['id'],'conversation_version':conv['version'],'assignment_version':assignment['revision'],
  'assignee_id':care['id'],'reason':'合成恢复测试中安排当前客服','reauth_password':password})
kept=svc.save(owner,'customer',{'account_id':account['id'],'name':'合成恢复保留客户','need':'软件','stage':'待跟进','owner':'capacity-owner'})
other=svc.save(owner,'customer',{'account_id':account['id'],'name':'合成恢复身份核对客户','need':'软件','stage':'待跟进','owner':'capacity-owner'})
link=svc.customer_links.link(owner,kept['id'],other['id'],'合成大容量恢复测试身份关联证据')
leads=svc.store.list('lead',limit=1);deleted=leads[0]
with svc.store.connect() as db:backed_records=db.execute('SELECT count(*) FROM records').fetchone()[0]
backup=svc.store.backup();backup_path=folder/'backups'/backup;backup_bytes=backup_path.stat().st_size;assert backup_bytes>512*1024*1024
svc.action(owner,'delete',deleted['source_id'])
svc.access.update_member(owner,{'id':care['id'],'role':'客服','active':False,'accounts':[account['id']],'password':password})
discarded=svc.save(owner,'customer',{'account_id':account['id'],'name':'备份后合成资料','need':'软件','stage':'待跟进','owner':'capacity-owner'})
refusal=svc.save(owner,'suppression',{'account_id':account['id'],'identity':'restore-subject-'+uid(),'scope':'此账号所有用途','reason':'备份之后明确禁止联系'})
svc.customer_links.unlink(owner,link['id'],'备份之后核实错误并撤销身份关联')
svc.store.secret('token:'+account['id'],'SYNTHETIC-RESTORE-SECRET')
svc.store.setting('embedding_budget',{'day':now()[:10],'used':17})
with svc.store.connect() as db:db.execute('INSERT OR REPLACE INTO quota_usage VALUES (?,?,?,?)',('synthetic-recovery','used-after-backup',1,'ACCEPTED'))

server=LocalServer(svc);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();fingerprint=source_digest(root)
def call(path,data=None,session=None):
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=180)
    headers={'Origin':server.origin,'Content-Type':'application/json'}
    if session:headers.update(Cookie=session['cookie'],**{'X-CSRF':session['csrf']})
    conn.request('POST' if data is not None else 'GET',path,json.dumps(data) if data is not None else None,headers)
    response=conn.getresponse();cookie=response.getheader('Set-Cookie','').split(';')[0];status=response.status;raw=response.read();conn.close()
    return status,json.loads(raw),cookie
try:
    status,login,cookie=call('/api/login',{'name':'capacity-owner','password':password});assert status==200
    session={'cookie':cookie,'csrf':login['csrf']};complete_login(server,session,login,password)
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=180);started=time.perf_counter()
    conn.request('POST','/api/backups/restore-stream',json.dumps({'name':backup,'password':password}),{'Origin':server.origin,'Content-Type':'application/json','Cookie':session['cookie'],'X-CSRF':session['csrf']})
    response=conn.getresponse();assert response.status==200;result=None;phases=[];last_phase='';last_count=0;lines=0
    for raw in response:
        value=json.loads(raw);lines+=1
        if value['type']=='error':raise AssertionError(value)
        if value['type']=='result':result=value['result'];continue
        if value['phase']!=last_phase or value['done']-last_count>=10000:
            print(json.dumps(dict(value,memory=memory())),flush=True);last_phase=value['phase'];last_count=value['done'];phases.append(last_phase)
    conn.close();elapsed=time.perf_counter()-started;assert result
    assert call('/api/me',session=session)[0]==403
    with svc.store.connect() as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert db.execute('SELECT active FROM users WHERE id=?',(care['id'],)).fetchone()[0]==0
        assert not db.execute("SELECT 1 FROM conversation_assignments WHERE conversation_id=? AND assignee_id!=''",(conv['id'],)).fetchone()
        assert db.execute("SELECT units FROM quota_usage WHERE job_id='used-after-backup'").fetchone()[0]==1
        records=db.execute('SELECT count(*) FROM records').fetchone()[0];assert records==backed_records-result['removed_by_deletion_replay']+result['preserved_current_safety']['inserted']
        event_count=db.execute('SELECT count(*) FROM events').fetchone()[0]
    for rid in (deleted['id'],deleted['source_id'],discarded['id']):
        try:svc.store.get(rid)
        except ValueError:pass
        else:raise AssertionError('Deleted or post-backup data reappeared')
    assert svc.store.get(kept['id'])['name']=='合成恢复保留客户' and svc.store.secret('token:'+account['id'])==''
    assert svc.store.get(refusal['id'])['reason']=='备份之后明确禁止联系' and svc.store.get(link['id'])['status']=='已撤销'
    assert svc.store.setting('embedding_budget')['used']==17 and svc.store.setting('policy')['paused']
    usage=memory();assert usage['peak_working_bytes']<512*1024*1024 and elapsed<4*3600 and fingerprint==source_digest(root)
    report={'version':VERSION,'source_sha256':fingerprint,'passed':True,'backup_bytes':backup_bytes,'records':records,'events':event_count,'seconds':round(elapsed,3),
      'memory':usage,'progress_lines':lines,'phases':list(dict.fromkeys(phases)),'removed':result['removed_by_deletion_replay'],'preserved_current_safety':result['preserved_current_safety'],
      'scope':'同机同Windows用户，十万来源/十万线索及额外合成业务记录、十万完成事件/执行元数据；真实MFA及HTTP阶段流，备份大于512MiB，删除/撤权/因素/额度/预算保留与完整性均核对。不是异机迁移、物理断电或24小时RPO的验收。'}
    from recovery_evidence_v13 import verify
    report=verify(report)
    (root/'work/recovery-v13.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=True),flush=True)
finally:server.shutdown();server.server_close();thread.join()
