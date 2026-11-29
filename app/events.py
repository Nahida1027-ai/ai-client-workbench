"""Scoped, durable internal event processing and explicit failure replay."""
import datetime as dt
import json
import sqlite3
import threading
import time
from .security import protect,unprotect
from .privacy import mask_text
from .store import uid,now

HANDLERS={'source.ingested.v1':('source','source.analyze','来源规则评分'),
          'conversation.recorded.v1':('conversation','conversation.evaluate','客服记录处理'),
          'message.received.v1':('conversation','conversation.evaluate','入站消息处理')}
STATES={'PENDING','PROCESSING','DONE','FAILED','PAUSED','CANCELLED'}
MESSAGES={'':'尚无处理错误','PROCESSING_ERROR':'处理异常，可核对原记录后重新排队',
 'STORAGE_ERROR':'本机存储操作失败，请检查可用空间和数据目录',
 'LOCAL_ACCESS_ERROR':'本机数据访问失败，请检查Windows用户及目录权限',
 'PERMISSION_CHANGED':'后台任务权限已暂停，恢复权限后继续',
 'TARGET_INVALID':'目标已删除、类型错误或业务条件已不再有效',
 'INPUT_CHANGED':'原记录或客服模式已改变，请按当前内容人工重新处理',
 'PROCESS_INTERRUPTED':'上次处理被中断，已等待恢复',
 'RESTORED':'备份恢复后取消旧事件，不自动重放',
 'REPLAY_PERMISSION_CHANGED':'重新排队成员已失去相应权限，已取消本次重放',
 'UNSUPPORTED':'此事件仅作业务通知，没有可重放的处理器'}


class EventEngine:
    def __init__(self,core):self.core=core;self.store=core.store;self.local=threading.local()
    def member(self,user):
        if self.core.systems.is_actor(user):raise PermissionError('系统任务不能使用事件控制台')
        user=self.core.current_user(user['id'])
        if user['role'] not in ('所有者','运营','客服','审计只读'):raise PermissionError('当前角色不能查看事件控制台')
        return user
    def snapshot(self,event,record):
        basis={'record_version':record['version']}
        if event['type'] in ('conversation.recorded.v1','message.received.v1'):
            basis.update(config=self.core.autocare.config(record['account_id'])['version'],inbound=record.get('last_inbound_id',''))
        return basis
    def row(self,db,event_id):
        row=db.execute('''SELECT e.id,e.type,e.aggregate_id,e.status,e.created_at,
          r.account_id,r.kind,COALESCE(m.revision,e.id||':legacy') AS version,
          COALESCE(m.attempts,0) AS attempts,COALESCE(m.code,'') AS code,m.basis,m.updated_at
          FROM events e JOIN records r ON r.id=e.aggregate_id
          LEFT JOIN event_meta m ON m.event_id=e.id WHERE e.id=?''',(event_id,)).fetchone()
        if not row:raise ValueError('事件或关联证据已不存在')
        return dict(row)
    def allowed(self,user,event,write=False):
        self.core.check_account(user,event['account_id'])
        spec=HANDLERS.get(event['type'])
        if user['role']=='客服' and (not spec or spec[0]!='conversation' or event['kind']!='conversation'):raise PermissionError('客服仅可查看或处理客服事件')
        if user['role']=='客服':self.core.assignments.check(user,self.store.get(event['aggregate_id']))
        if write:
            if not spec:raise ValueError('此事件没有可重放的处理器')
            self.core.writable(user,spec[0])
        return spec
    def retry_reason(self,user,event):
        if event['status']!='FAILED':return '只有失败事件可以重新排队'
        try:
            spec=self.allowed(user,event,True)
            if not event.get('basis'):return '旧事件缺少执行凭据，请人工核对原记录'
            record=self.store.get(event['aggregate_id'])
            if record['kind']!=spec[0]:return MESSAGES['TARGET_INVALID']
            if json.loads(unprotect(event['basis']))!=self.snapshot(event,record):return MESSAGES['INPUT_CHANGED']
            if not self.core.systems.grant(record['account_id'],spec[1])['enabled']:return MESSAGES['PERMISSION_CHANGED']
        except (PermissionError,ValueError):return '当前权限或关联证据不允许重放'
        return ''
    def public(self,user,event):
        reason=self.retry_reason(user,event)
        return {key:event.get(key) for key in ('id','type','aggregate_id','account_id','status','created_at','version','attempts','updated_at')}|{
          'name':HANDLERS.get(event['type'],('','','业务通知'))[2],
          'code':event['code'],'message':MESSAGES.get(event['code'],MESSAGES['PROCESSING_ERROR']),
          'retry_allowed':not reason,'retry_blocked_reason':reason}
    def page(self,user,account_id='',status='FAILED',cursor='',limit=30):
        user=self.member(user)
        if status and status not in STATES:raise ValueError('无效事件状态')
        if type(limit) is not int or not 1<=limit<=100:raise ValueError('每页条数需为1至100')
        if account_id:self.core.check_account(user,account_id)
        accounts=self.core.accounts(user);index=self.store.query
        binding=index.tag('events',json.dumps([user['id'],user['role'],accounts,account_id,status,self.core.assignments.epoch(user)],ensure_ascii=False))
        state=index.decode(cursor) if cursor else {'issued':time.time(),'binding':binding,'after':None}
        if state.get('binding')!=binding:raise ValueError('权限或筛选已改变，请刷新事件列表')
        where=['r.kind IN (\'source\',\'conversation\',\'lead\')'];params=[]
        if accounts is not None:
            if not accounts:return {'items':[],'has_more':False,'next_cursor':None}
            where.append('r.account_id IN ('+','.join('?' for _ in accounts)+')');params.extend(accounts)
        if account_id:where.append('r.account_id=?');params.append(account_id)
        if user['role']=='客服':where.append("e.type IN ('conversation.recorded.v1','message.received.v1')")
        acl,acl_params=self.core.assignments.scope(user,'conversation')
        if acl:where.append(acl.removeprefix(' AND '));params+=acl_params
        if status:where.append('e.status=?');params.append(status)
        if state.get('after'):
            where.append('(e.created_at,e.id)<(?,?)');params.extend(state['after'])
        with self.store.connect() as db:
            ids=db.execute('SELECT e.id,e.created_at FROM events e JOIN records r ON r.id=e.aggregate_id WHERE '+' AND '.join(where)+' ORDER BY e.created_at DESC,e.id DESC LIMIT ?',params+[limit+1]).fetchall()
            events=[self.row(db,row['id']) for row in ids[:limit]]
        more=len(ids)>limit
        if events:state['after']=[events[-1]['created_at'],events[-1]['id']]
        return {'items':[self.public(user,event) for event in events],'has_more':more,'next_cursor':index.encode(state) if more else None}
    def history(self,user,event_id):
        user=self.member(user)
        with self.store.connect() as db:
            event=self.row(db,event_id);self.allowed(user,event)
            runs=[dict(r) for r in db.execute('SELECT attempt,status,code,started_at,finished_at FROM event_runs WHERE event_id=? ORDER BY attempt DESC LIMIT 100',(event_id,))]
            retries=[dict(r) for r in db.execute('SELECT requested_by,reason,created_at FROM event_retries WHERE event_id=? ORDER BY created_at DESC LIMIT 100',(event_id,))]
        for request in retries:request['reason']=unprotect(request['reason'])
        return {'event':self.public(user,event),'runs':runs,'retries':retries,'history_limit':100}
    def retry(self,user,data):
        user=self.member(user)
        if user['role']=='审计只读':raise PermissionError('审计成员不能重放事件')
        reason=mask_text(str(data.get('reason','')).strip())
        if not 8<=len(reason)<=300:raise ValueError('请填写8至300字的核对与重新排队理由')
        self.core.access.reauthenticate(user,data.get('password',''))
        with self.store.lock,self.store.connect() as db:
            user=self.member(user);event=self.row(db,data.get('id'));self.allowed(user,event,True)
            if data.get('version')!=event['version']:raise ValueError('事件已被处理或排队，请刷新后核对')
            blocked=self.retry_reason(user,event)
            if blocked:raise ValueError(blocked)
            cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=1)).isoformat(timespec='seconds')
            if db.execute('SELECT count(*) FROM event_retries WHERE event_id=? AND created_at>?',(event['id'],cutoff)).fetchone()[0]>=10:raise ValueError('此事件一小时内已重新排队10次，请先排查原因')
            db.execute("UPDATE events SET status='PENDING' WHERE id=? AND status='FAILED'",(event['id'],))
            db.execute("UPDATE event_meta SET revision=?,updated_at=? WHERE event_id=?",(uid(),now(),event['id']))
            db.execute('INSERT INTO event_retries VALUES (?,?,?,?,?,?)',(uid(),event['id'],event['account_id'],user['id'],protect(reason),now()))
            self.store.log(user,'event.retry_requested',event['id'],reason,db=db,account_id=event['account_id'])
        return {'queued':True,'id':event['id']}
    def effect_key(self,actor,record_id,db):
        event_id=getattr(self.local,'event_id','')
        if not event_id:return ''
        if not self.core.systems.is_actor(actor):raise PermissionError('事件处理必须使用系统身份')
        self.core.systems.validate(actor)
        row=db.execute('SELECT aggregate_id,status FROM events WHERE id=?',(event_id,)).fetchone()
        if not row or row['status']!='PROCESSING' or row['aggregate_id']!=record_id or actor.root_id!=record_id:raise PermissionError('事件执行凭据不匹配')
        return 'event-effect:'+event_id
    def recover(self):
        # Called only at startup after the single-instance lock is held, never on a live worker.
        with self.store.lock,self.store.connect() as db:
            db.execute("UPDATE events SET status='PENDING' WHERE status='PROCESSING'")
            db.execute("UPDATE event_runs SET status='INTERRUPTED',code='PROCESS_INTERRUPTED',finished_at=? WHERE status='PROCESSING'",(now(),))
            for row in db.execute("SELECT event_id FROM event_meta WHERE token!=''").fetchall():
                db.execute("UPDATE event_meta SET token='',revision=?,code='PROCESS_INTERRUPTED',updated_at=? WHERE event_id=?",(uid(),now(),row[0]))
    def process(self,limit=20):
        with self.store.connect() as db:ids=[r[0] for r in db.execute("SELECT id FROM events WHERE status='PENDING' ORDER BY created_at,id LIMIT ?",(limit,))]
        for event_id in ids:self.run(event_id)
    def run(self,event_id):
        # Serializes claim, local effects and finalization with deletion, retry and task revocation.
        with self.store.lock:
            with self.store.connect() as db:
                event=db.execute("SELECT * FROM events WHERE id=? AND status='PENDING'",(event_id,)).fetchone()
                if not event:return
                event=dict(event);spec=HANDLERS.get(event['type'])
                try:record=self.store.get(event['aggregate_id'],db)
                except ValueError:
                    db.execute("UPDATE events SET status='CANCELLED' WHERE id=?",(event_id,))
                    return
                meta=db.execute('SELECT * FROM event_meta WHERE event_id=?',(event_id,)).fetchone()
                basis=json.loads(unprotect(meta['basis'])) if meta and meta['basis'] else self.snapshot(event,record)
                attempt=(meta['attempts'] if meta else 0)+1;token=uid();run_id=uid();stamp=now()
                db.execute("UPDATE events SET status='PROCESSING' WHERE id=?",(event_id,))
                db.execute('INSERT OR REPLACE INTO event_meta VALUES (?,?,?,?,?,?,?)',(event_id,uid(),attempt,'',protect(json.dumps(basis)),stamp,token))
                db.execute('INSERT INTO event_runs VALUES (?,?,?,?,?,?,?,?)',(run_id,event_id,record['account_id'],attempt,'PROCESSING','',stamp,''))
            status='DONE';code=''
            self.local.event_id=event_id
            try:
                if not spec:code='UNSUPPORTED'
                elif record['kind']!=spec[0]:status='CANCELLED';code='TARGET_INVALID'
                elif basis!=self.snapshot(event,record):status='CANCELLED';code='INPUT_CHANGED'
                else:
                    with self.store.connect() as db:
                        request=db.execute('SELECT requested_by FROM event_retries WHERE event_id=? ORDER BY rowid DESC LIMIT 1',(event_id,)).fetchone()
                    if request:
                        try:
                            requester=self.member({'id':request[0]});self.allowed(requester,dict(event,account_id=record['account_id']),True)
                        except PermissionError:
                            status='CANCELLED';code='REPLAY_PERMISSION_CHANGED'
                            return self._finish(event_id,run_id,token,status,code,record['account_id'])
                    actor=self.core.systems.issue(spec[1],record['account_id'],record['id'])
                    if spec[0]=='source':self.core.analyze(actor,record['id'])
                    elif self.core.autocare.config(record['account_id'])['mode'] in ('影子','自动') or any(w in record.get('question','') for w in ('不要联系','退订','别再联系')):
                        self.core.autocare.evaluate(actor,record['id'])
            except PermissionError:status='PAUSED';code='PERMISSION_CHANGED'
            except ValueError:status='CANCELLED';code='TARGET_INVALID'
            except sqlite3.Error:status='FAILED';code='STORAGE_ERROR'
            except OSError:status='FAILED';code='LOCAL_ACCESS_ERROR'
            except Exception:status='FAILED';code='PROCESSING_ERROR'
            finally:self.local.event_id=''
            self._finish(event_id,run_id,token,status,code,record['account_id'],spec)
    def _finish(self,event_id,run_id,token,status,code,account_id,spec=None):
            with self.store.connect() as db:
                # An unblocked grant may race a nested callback; keep that event schedulable.
                if status=='PAUSED' and spec and self.core.systems.grant(account_id,spec[1],db)['enabled']:status='PENDING'
                db.execute('UPDATE events SET status=? WHERE id=?',(status,event_id))
                db.execute("UPDATE event_meta SET revision=?,code=?,token='',updated_at=? WHERE event_id=? AND token=?",(uid(),code,now(),event_id,token))
                db.execute('UPDATE event_runs SET status=?,code=?,finished_at=? WHERE id=?',(status,code,now(),run_id))
                if status in ('FAILED','PAUSED'):self.store.log('系统事件处理','event.'+status.lower(),event_id,code,db=db,account_id=account_id)
