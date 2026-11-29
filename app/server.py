"""Loopback-only HTTP interface with session authentication and CSRF protection."""
import csv
import io
import json
import mimetypes
from pathlib import Path
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from .service import SCHEMAS
from .store import now
from . import VERSION
from .mfa import MFARequired


class LocalServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,service,port=0):
        super().__init__(('127.0.0.1',port),Handler)
        self.service=service
        self.sessions={}
        self.auth_lock=threading.RLock()
        self.attempts={}
        self.launch_key=secrets.token_urlsafe(32)
        self.origin=f'http://127.0.0.1:{self.server_port}'
        from .auth_gateway import AuthGateway
        self.auth=AuthGateway(self)


class Handler(BaseHTTPRequestHandler):
    server_version='AIClientLocal/0.2'
    def log_message(self,*args):
        pass # No URL/query or user-content logging.

    def reply(self,value,status=200,content_type='application/json; charset=utf-8',extra=None,private_view=False):
        if 'json' in content_type and not private_view:
            from .privacy import project_response
            value=self.server.service.public_response(self.actor,value) if getattr(self,'actor',None) else project_response(value)
        body=json.dumps(value,ensure_ascii=False).encode() if 'json' in content_type else value
        self.send_response(status)
        for key,val in {'Content-Type':content_type,'Content-Length':str(len(body)),
              'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
              'Referrer-Policy':'no-referrer',
              'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
              **(extra or {})}.items():
            self.send_header(key,val)
        self.end_headers()
        try:self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError):pass

    def stream_restore(self,user,data):
        sent=False;disconnected=False
        def emit(value):
            nonlocal sent,disconnected
            if disconnected:return
            try:
                if not sent:
                    self.protocol_version='HTTP/1.1';self.send_response(200)
                    for key,value_header in {'Content-Type':'application/x-ndjson; charset=utf-8','Transfer-Encoding':'chunked',
                      'Connection':'close','Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'}.items():self.send_header(key,value_header)
                    self.end_headers();sent=True;self.close_connection=True
                raw=(json.dumps(value,ensure_ascii=False)+'\n').encode()
                self.wfile.write(format(len(raw),'X').encode()+b'\r\n'+raw+b'\r\n');self.wfile.flush()
            except OSError:disconnected=True
        try:
            result=self.server.service.backups.restore(user,data.get('name'),data.get('password',''),
              progress=lambda value:emit(dict(value,type='progress')))
            with self.server.auth_lock:self.server.sessions.clear()
            emit({'type':'result','result':result})
        except Exception as exc:
            if not sent and not disconnected:raise
            emit({'type':'error','error':str(exc) if isinstance(exc,(ValueError,PermissionError)) else '恢复未获得成功确认，请重新登录核对当前资料，不要立即重复恢复'})
        finally:
            if sent and not disconnected:
                try:self.wfile.write(b'0\r\n\r\n');self.wfile.flush()
                except OSError:pass

    def authenticated(self,write=False):
        return self.server.auth.authenticated(self,write)

    def do_GET(self):self.handle_api(False)
    def do_POST(self):self.handle_api(True)

    def stream_export(self,user,data):
        svc=self.server.service;svc.owner(user);svc.access.reauthenticate(user,data.get('password',''))
        kind=data.get('kind','lead');account_id=data.get('account_id','');query=data.get('q','')
        private=svc.access.export_sensitive(user,data)
        from .privacy import public_record
        sent=False;count=0
        def check():
            fresh,_,_=self.authenticated();svc.owner(fresh)
            if fresh['id']!=user['id']:raise PermissionError('导出会话已改变')
        try:
            with svc.store.connect() as db:
                db.execute('BEGIN')
                fields=set();total=0;scopes={}
                for record in svc.records.iter_all(user,kind,account_id,query,db=db,sensitive_query=private):
                    scope_id=record['id'] if kind=='account' else record.get('account_id','')
                    if scope_id:scopes[scope_id]=scopes.get(scope_id,0)+1
                    secondary=record.get('secondary_account_id')
                    if secondary:scopes[secondary]=scopes.get(secondary,0)+1
                    record=record if private else public_record(record)
                    fields.update(record);total+=1
                    if total%200==0:check()
                check();self.protocol_version='HTTP/1.1';self.send_response(200)
                for key,value in {'Content-Type':'text/csv; charset=utf-8','Content-Disposition':'attachment; filename="'+kind+'.csv"',
                     'Connection':'close','Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
                     'X-Export-Rows':str(total),'Transfer-Encoding':'chunked'}.items():self.send_header(key,value)
                self.end_headers();sent=True;self.close_connection=True
                def emit(text):
                    body=text.encode('utf8')
                    if body:self.wfile.write(f'{len(body):X}\r\n'.encode()+body+b'\r\n')
                output=io.StringIO();output.write('\ufeff');writer=csv.DictWriter(output,fieldnames=sorted(fields));writer.writeheader()
                def safe(value):
                    text=json.dumps(value,ensure_ascii=False) if isinstance(value,(dict,list)) else ('' if value is None else str(value))
                    return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text
                for record in svc.records.iter_all(user,kind,account_id,query,db=db,sensitive_query=private):
                    record=record if private else public_record(record)
                    if count%200==0:check()
                    writer.writerow({k:safe(v) for k,v in record.items()});count+=1
                    if output.tell()>=65536:
                        emit(output.getvalue());output.seek(0);output.truncate(0)
                check();emit(output.getvalue())
            # Close the read snapshot and durably commit all account-scoped
            # audit rows before the final HTTP chunk confirms completion.
            check()
            with svc.store.connect() as audit_db:
                for scope_id,scope_count in (scopes or {account_id:count}).items():
                    svc.store.log(user,'export.completed_sensitive' if private else 'export.completed',kind,f'{scope_count} scoped rows; '+str(data.get('reason',''))[:300],account_id=scope_id,db=audit_db)
            self.wfile.write(b'0\r\n\r\n');self.wfile.flush()
        except Exception:
            if not sent:raise
            self.close_connection=True
            try:svc.store.log(user,'export.interrupted',kind,f'{count} rows; result incomplete')
            except Exception:pass

    def handle_api(self,write):
        try:
            path=urlparse(self.path).path
            if path in ('/api/backups/restore','/api/backups/restore-stream') and write:
                if self.server.service.gate.maintenance:raise ValueError('已有恢复任务正在进行，请等待完成，不要重复提交')
                self.handle_request(write)
            elif path=='/api/status' and not write:
                self.handle_request(write)
            else:
                with self.server.service.gate.operation():self.handle_request(write)
        except ValueError as exc:self.reply({'error':str(exc)},503)

    def handle_request(self,write):
        self.actor=None
        try:
            if self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}':
                raise PermissionError('本服务仅接受本机工作台请求')
            if write and self.headers.get('Origin')!=self.server.origin:
                raise PermissionError('跨站请求被阻止')
            if write and self.headers.get('Content-Type','').split(';')[0]!='application/json':
                raise ValueError('仅接受JSON请求')
            path=urlparse(self.path).path
            query=parse_qs(urlparse(self.path).query)
            svc=self.server.service
            data={}
            if write:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=15*1024*1024:
                    raise ValueError('请求为空或超过15MB')
                data=json.loads(self.rfile.read(length))
                if not isinstance(data,dict):raise ValueError('请求须为对象')
            if not path.startswith('/api/'):
                if write:raise ValueError('无效的请求')
                assets={'/':'index.html','/app.js':'app.js','/enhancements.js':'enhancements.js','/operations.js':'operations.js','/reporting.js':'reporting.js','/pagination.js':'pagination.js','/privacy.js':'privacy.js','/events.js':'events.js','/auth.js':'auth.js','/assignments.js':'assignments.js','/leadops.js':'leadops.js','/recovery.js':'recovery.js','/backup_plan.js':'backup_plan.js','/scoring.js':'scoring.js','/style.css':'style.css'}
                if path not in assets:
                    self.reply({'error':'页面不存在'},404);return
                file=Path(__file__).parent/'web'/assets[path]
                mime='text/html' if path=='/' else 'application/javascript' if path.endswith('.js') else 'text/css'
                self.reply(file.read_bytes(),content_type=mime+'; charset=utf-8');return
            if path=='/api/status' and not write:
                maintenance=svc.gate.maintenance
                self.reply({'initialized':True if maintenance else bool(svc.users()),'version':VERSION,'maintenance':maintenance});return
            if path in ('/api/login','/api/setup') and write:
                with self.server.auth_lock:
                    key=str(data.get('name',''))[:50]
                    failures=[t for t in self.server.attempts.get(key,[]) if t>time.time()-300]
                    if len(failures)>=5:
                        raise ValueError('登录失败过多，请5分钟后再试')
                    try:
                        if path=='/api/setup':
                            if not secrets.compare_digest(self.headers.get('X-Launch-Key',''),self.server.launch_key):
                                raise PermissionError('请从EXE打开初始化页面')
                            user=svc.create_user(data)
                        else:
                            user=svc.authenticate(str(data.get('name','')),str(data.get('password','')),audit=False)
                    except (ValueError,PermissionError):
                        self.server.attempts[key]=failures+[time.time()]
                        raise
                    self.server.attempts.pop(key,None)
                    token,session=self.server.auth.password_session(user)
                self.server.auth.response(self,user,token,session);return
            user,session,token=self.authenticated(write)
            self.actor=user
            if write and self.server.auth.sensitive(path,data):self.server.auth.step_up(user,session,path,data)
            if self.server.auth.handle(self,path,write,data,user,session,token):return
            if path=='/api/openapi.json' and not write:
                from .contracts import document
                self.reply(document(self.server.origin));return
            if path=='/api/me' and not write:
                self.reply({'user':user,'csrf':session['csrf'],'schemas':SCHEMAS,'capabilities':svc.access.capabilities(user)});return
            if path=='/api/logout' and write:
                with self.server.auth_lock:self.server.sessions.pop(token,None)
                self.reply({'ok':True},extra={'Set-Cookie':'ai_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'});return
            if path=='/api/stats' and not write:
                self.reply(svc.statistics(user));return
            if path=='/api/analytics' and not write:
                svc.access.read_kind(user,'lead')
                self.reply(svc.analytics.report(user,int(query.get('days',['30'])[0]),query.get('account_id',[''])[0]));return
            if path=='/api/record' and not write:
                record=svc.get(user,query.get('id',[''])[0])
                if record['kind'] in ('source','customer','conversation','draft'):
                    svc.store.log(user,record['kind']+'.viewed',record['id'],'single record within assigned scope')
                self.reply(record);return
            if path=='/api/export/stream' and write:
                self.stream_export(user,data);return
            if path.startswith('/api/records-page/') and not write:
                kind=path.rsplit('/',1)[1]
                result=svc.records.page(user,kind,query.get('account_id',[''])[0],query.get('q',[''])[0],query.get('cursor',[''])[0],int(query.get('limit',['30'])[0]))
                if kind in ('source','customer','conversation','draft'):
                    scopes={}
                    for item in result['items']:scopes[item['account_id']]=scopes.get(item['account_id'],0)+1
                    for scope_id,count in (scopes or {query.get('account_id',[''])[0]:0}).items():
                        svc.store.log(user,kind+'.viewed','',f'{count} records; paginated within assigned scope',account_id=scope_id)
                self.reply(result);return
            if path=='/api/conversations/activity' and write:
                self.reply(svc.analytics.add_activity(user,data.get('conversation_id'),data));return
            if path=='/api/conversations/assign' and write:
                self.reply(svc.assignments.assign(user,data));return
            if path=='/api/conversations/assignees' and not write:
                self.reply(svc.assignments.candidates(user,query.get('account_id',[''])[0]));return
            if path=='/api/conversations/assignment-history' and not write:
                self.reply(svc.assignments.history(user,query.get('conversation_id',[''])[0]));return
            if path=='/api/leads/assignees' and not write:
                self.reply(svc.leadops.candidates(user,query.get('account_id',[])));return
            if path=='/api/leads/bulk' and write:
                self.reply(svc.leadops.apply(user,data));return
            if path=='/api/scoring-policy':
                self.reply(svc.scoring.save(user,data) if write else svc.scoring.state(user,query.get('account_id',[''])[0]));return
            if path=='/api/scoring-policy/publish' and write:
                self.reply(svc.scoring.publish(user,data));return
            if path=='/api/scoring-policy/regrade' and write:
                self.reply(svc.scoring.start_regrade(user,data));return
            if path=='/api/scoring-policy/restore' and write:
                self.reply(svc.scoring.restore(user,data));return
            if path=='/api/scoring-policy/preview' and write:
                self.reply(svc.scoring.preview(user,data));return
            if path=='/api/scoring-policy/history' and not write:
                self.reply(svc.scoring.revisions(user,query.get('account_id',[''])[0],int(query.get('before',['0'])[0]),int(query.get('limit',['30'])[0])));return
            if path=='/api/leads/score-history' and not write:
                self.reply(svc.scoring.evaluations(user,query.get('lead_id',[''])[0],int(query.get('before',['0'])[0]),int(query.get('limit',['30'])[0])));return
            if path=='/api/settings':
                self.reply(svc.settings(user,data if write else None));return
            if path=='/api/action' and write:
                self.reply(svc.action(user,data.get('name'),data.get('id'),data.get('data')));return
            if path=='/api/import' and write:
                self.reply(svc.import_csv(user,data.get('text',''),data.get('account_id',''),data.get('basis',''),data.get('commit',False)));return
            if path=='/api/imports/columns' and write:
                self.reply(svc.imports.columns(user,data.get('text',''),data.get('account_id')));return
            if path=='/api/imports/preview' and write:
                self.reply(svc.imports.preview(user,data));return
            if path=='/api/imports/commit' and write:
                self.reply(svc.imports.commit(user,data.get('id'),data.get('version')));return
            if path=='/api/imports/control' and write:
                self.reply(svc.imports.control(user,data.get('id'),data.get('action')));return
            if path=='/api/imports/errors' and not write:
                self.reply({'csv':svc.imports.errors_csv(user,query.get('id',[''])[0])});return
            if path=='/api/imports/job' and not write:
                self.reply(svc.imports.get(user,query.get('id',[''])[0],query.get('preview',[''])[0]=='1'));return
            if path=='/api/users':
                svc.owner(user)
                if write:svc.access.reauthenticate(user,data.get('owner_password',''))
                self.reply(svc.create_user(data,user) if write else svc.users());return
            if path=='/api/user-access' and write:
                result=svc.access.update_member(user,data)
                with self.server.auth_lock:
                    for key in list(self.server.sessions):
                        if self.server.sessions[key]['user_id']==data.get('id'):self.server.sessions.pop(key)
                self.reply(result);return
            if path=='/api/sensitive/view' and write:
                self.reply(svc.access.reveal(user,data.get('id'),data.get('password',''),data.get('reason','')),private_view=True);return
            if path=='/api/system-tasks':
                self.reply(svc.systems.update(user,data) if write else svc.systems.list(user,query.get('account_id',[''])[0]));return
            if path=='/api/events' and not write:
                self.reply(svc.events.page(user,query.get('account_id',[''])[0],query.get('status',['FAILED'])[0],query.get('cursor',[''])[0],int(query.get('limit',['30'])[0])));return
            if path=='/api/events/history' and not write:
                self.reply(svc.events.history(user,query.get('id',[''])[0]));return
            if path=='/api/events/retry' and write:
                self.reply(svc.events.retry(user,data));return
            if path=='/api/password' and write:
                svc.access.reauthenticate(user,data.get('old_password',''))
                from .security import password_hash
                encoded=password_hash(data.get('new_password',''))
                with svc.store.connect() as db:db.execute('UPDATE users SET password=? WHERE id=?',(encoded,user['id']))
                with self.server.auth_lock:
                    for key in list(self.server.sessions):
                        if self.server.sessions[key]['user_id']==user['id'] and key!=token:self.server.sessions.pop(key)
                svc.store.log(user,'password.changed')
                self.reply({'ok':True});return
            if path=='/api/backup' and write:
                svc.owner(user)
                svc.access.reauthenticate(user,data.get('password',''))
                self.reply(svc.backup_plan.manual(user));return
            if path=='/api/backup-plan':
                self.reply(svc.backup_plan.configure(user,data) if write else svc.backup_plan.status(user));return
            if path=='/api/backup-plan/check' and write:
                self.reply(svc.backup_plan.check_task(user));return
            if path=='/api/backups' and not write:
                self.reply(svc.backups.list(user));return
            if path=='/api/backups/restore' and write:
                result=svc.backups.restore(user,data.get('name'),data.get('password',''))
                with self.server.auth_lock:self.server.sessions.clear()
                self.reply(result);return
            if path=='/api/backups/restore-stream' and write:
                self.stream_restore(user,data);return
            if path=='/api/retention' and write:
                svc.owner(user)
                self.reply(svc.retention_cleanup());return
            if path=='/api/knowledge/preview' and write:
                result=svc.knowledge.preview(user,data)
                fresh,_,_=self.authenticated(write=True)
                svc.writable(fresh,'knowledge');svc.check_account(fresh,data.get('account_id',''))
                self.actor=fresh
                self.reply(result);return
            if path=='/api/knowledge/history' and not write:
                self.reply(svc.knowledge.history(user,query.get('id',[''])[0]));return
            if path=='/api/knowledge/restore' and write:
                self.reply(svc.knowledge.restore(user,data.get('id'),data.get('version')));return
            if path=='/api/knowledge/search' and write:
                self.reply(svc.knowledge.search(user,data.get('account_id'),str(data.get('question',''))[:3000]));return
            if path=='/api/knowledge/semantic-index' and write:
                self.reply(svc.knowledge.build_semantic(user,data.get('account_id')));return
            if path=='/api/autocare/status' and not write:
                account_id=query.get('account_id',[''])[0];svc.check_account(user,account_id)
                self.reply({'config':svc.autocare.config(account_id),'readiness':svc.autocare.readiness(user,account_id)});return
            if path=='/api/autocare/mode' and write:
                self.reply(svc.autocare.set_mode(user,data.get('account_id'),data.get('mode')));return
            if path=='/api/autocare/evaluate' and write:
                self.reply(svc.autocare.evaluate(user,data.get('conversation_id')));return
            if path=='/api/autocare/review' and write:
                self.reply(svc.autocare.review(user,data.get('id'),data.get('verdict'),data.get('reason')));return
            if path=='/api/autocare/enable-conversation' and write:
                self.reply(svc.autocare.enable_conversation(user,data.get('id')));return
            if path=='/api/customers/link' and write:
                self.reply(svc.customer_links.link(user,data.get('left_id'),data.get('right_id'),data.get('evidence','')));return
            if path=='/api/customers/unlink' and write:
                self.reply(svc.customer_links.unlink(user,data.get('id'),data.get('reason','')));return
            if path=='/api/customers/related' and not write:
                self.reply(svc.customer_links.related(user,query.get('id',[''])[0]));return
            if path=='/api/permissions' and write:
                self.reply(svc.delivery.permissions(user,data));return
            if path=='/api/permissions/revoke' and write:
                self.reply(svc.delivery.revoke(user,data.get('id'),data.get('reason','')));return
            if path=='/api/delivery/reconcile' and write:
                svc.owner(user);svc.access.reauthenticate(user,data.get('password',''))
                self.reply(svc.delivery.reconcile(user,data.get('id'),data.get('outcome'),data.get('evidence','')));return
            if path=='/api/delivery/check' and write:
                svc.writable(user,'conversation');draft=svc.get(user,data.get('draft_id'))
                if draft['kind']!='draft':raise ValueError('请选择客服草稿')
                self.reply({'reasons':svc.delivery.reasons(user,draft)});return
            if path=='/api/audit' and not write:
                if user['role'] not in ('所有者','审计只读'):raise PermissionError('需要审计权限')
                with svc.store.connect() as db:
                    scope=svc.accounts(user)
                    where='' if scope is None else (' WHERE account_id IN ('+','.join('?' for _ in scope)+')' if scope else ' WHERE 0')
                    rows=[dict(r) for r in db.execute('SELECT * FROM audit'+where+' ORDER BY id DESC LIMIT 500',scope or [])]
                self.reply(rows);return
            if path=='/api/oauth/start' and write:
                self.reply(svc.oauth_start(user,data.get('account_id'),data));return
            if path=='/api/oauth/finish' and write:
                self.reply(svc.oauth_finish(user,data.get('account_id'),data));return
            if path=='/api/oauth/refresh' and write:
                self.reply(svc.douyin_oauth.refresh(user, data.get('account_id')));return
            if path=='/api/oauth/webhook-config':
                result = svc.douyin_webhooks.configure(user, data) if write else svc.douyin_webhooks.config(user, query.get('application_id',[''])[0])
                self.reply(result);return
            if path=='/api/export' and write:
                svc.owner(user)
                svc.access.reauthenticate(user,data.get('password',''))
                private=svc.access.export_sensitive(user,data)
                kind=data.get('kind','lead');records=svc.list(user,kind)
                if not private:
                    from .privacy import public_record
                    records=[public_record(record) for record in records]
                output=io.StringIO();fields=sorted({k for r in records for k in r})
                writer=csv.DictWriter(output,fieldnames=fields);writer.writeheader()
                def safe(v):
                    text=json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v or '')
                    return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text
                writer.writerows({k:safe(v) for k,v in row.items()} for row in records)
                svc.store.log(user,'export.sensitive' if private else 'export',kind,f'{len(records)} rows; '+str(data.get('reason',''))[:300])
                self.reply({'csv':'\ufeff'+output.getvalue()});return
            if path=='/api/cleanup-account' and write:
                svc.owner(user);svc.access.reauthenticate(user,data.get('password',''))
                account=svc.get(user,data.get('id',''))
                if account['kind']!='account' or account.get('status')=='已授权':raise ValueError('请先断开该账号再清理')
                with svc.store.lock,svc.store.connect() as db:
                    if db.execute("SELECT 1 FROM delivery_jobs WHERE account_id=? AND status IN ('CALLING','UNKNOWN')",(account['id'],)).fetchone():
                        raise ValueError('此账号有在途或未知发送结果，请先在发送队列核对后再清理账号')
                    ids=[r[0] for r in db.execute('SELECT id FROM records WHERE account_id=?',(account['id'],))]
                    ids.extend(r['id'] for r in svc.store.list('identity_link') if r.get('secondary_account_id')==account['id'])
                    ids.append(account['id'])
                    svc.backups.remember_deletion(ids)
                    for rid in ids:
                        svc.store.query.remove(db,rid)
                        db.execute('DELETE FROM records WHERE id=?',(rid,));db.execute('DELETE FROM dedup WHERE record_id=?',(rid,))
                        svc.store.delete_events(db,rid)
                        db.execute('DELETE FROM record_versions WHERE id=?',(rid,))
                        db.execute('DELETE FROM knowledge_chunks WHERE doc_id=?',(rid,))
                    job_ids=[r[0] for r in db.execute('SELECT id FROM delivery_jobs WHERE account_id=?',(account['id'],))]
                    for job_id in job_ids:db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=? AND status='RESERVED'",(job_id,))
                    db.execute('DELETE FROM delivery_jobs WHERE account_id=?',(account['id'],))
                    db.execute('DELETE FROM import_payloads WHERE job_id IN (SELECT id FROM import_jobs WHERE account_id=?)',(account['id'],))
                    db.execute('DELETE FROM import_jobs WHERE account_id=?',(account['id'],))
                    with svc.imports.cache_lock:svc.imports.cache.clear()
                    db.execute('DELETE FROM secrets WHERE key IN (?,?)',('token:'+account['id'],'oauth:'+account['id']))
                    db.execute('DELETE FROM douyin_inbox WHERE account_id=?', (account['id'],))
                svc.store.log(user,'account.data_deleted',account['id'],account_id=account['id'])
                self.reply({'deleted':len(ids)});return
            if path.startswith('/api/records/'):
                kind=path.rsplit('/',1)[1]
                if write:
                    self.reply(svc.save(user,kind,data.get('record',{}),data.get('id'),data.get('version')))
                else:
                    rows=svc.list(user,kind,limit=10000)
                    if kind in ('source','customer','conversation','draft'):
                        svc.store.log(user,kind+'.viewed','',f'{len(rows)} records within assigned scope')
                    q=query.get('q',[''])[0].casefold()
                    if q:rows=[r for r in rows if q in json.dumps(svc.public_response(user,r),ensure_ascii=False).casefold()]
                    self.reply(rows,extra={'X-Result-Limit':'10000','X-Result-Limit-Reached':str(len(rows)>=10000).lower()})
                return
            self.reply({'error':'接口不存在'},404)
        except MFARequired as exc:self.reply({'error':str(exc),'code':'MFA_STEP_UP','need_password':exc.need_password,'need_code':exc.need_code},428)
        except PermissionError as exc:self.reply({'error':str(exc)},403)
        except (ValueError,KeyError,TypeError) as exc:self.reply({'error':str(exc)},400)
        except Exception:
            # Never return exception strings containing credentials or raw user records.
            self.reply({'error':'处理失败，数据已保留。请检查本机数据权限或重启程序后重试。'},500)


def run_worker(service,stop):
    """Run scoped local jobs and rechecked delivery; never invoke remote AI implicitly."""
    while not stop.wait(2):
        try:
            with service.gate.operation():worker_cycle(service)
        except Exception:
            continue


def worker_cycle(service):
    with service.store.connect() as anchor:
        anchor.execute('SELECT 1 FROM records LIMIT 1').fetchone()
        return _worker_cycle(service)


def _worker_cycle(service):
            from .freshness import refresh_daily
            service.systems.rebuild_indexes(limit=500)
            service.imports.process(limit=100)
            if service.store.setting('retention_last_run').get('day')!=now()[:10]:
                service.retention_cleanup()
            service.events.process(limit=20)
            with service.store.connect() as db:jobs=db.execute("SELECT id,account_id FROM delivery_jobs WHERE status='QUEUED' ORDER BY created_at LIMIT 20").fetchall()
            for job in jobs:
                try:
                    actor=service.systems.issue('delivery.dispatch',job['account_id'],job['id'])
                    service.delivery.dispatch(actor,job['id'])
                except (PermissionError,ValueError):service.delivery.cancel_job(job['id'],'系统执行权限或关联记录已失效，请重新审核提交')
            service.scoring.process_regrades()
            refresh_daily(service)
