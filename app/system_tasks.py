"""Non-login, account- and resource-bound identities for trusted background code."""
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass,field
import datetime as dt
import weakref
import threading
import json
from .store import now,uid

TASKS={
 'source.analyze':('来源规则评分',{'account','source'},set()),
 'source.import':('后台来源导入',{'account','source'},{'source'}),
 'conversation.evaluate':('客服影子评估与已准入标准问答',{'account','conversation','faq','suppression','draft','auto_eval'},{'suppression'}),
 'delivery.dispatch':('已审核消息队列执行',{'account','conversation','faq','suppression','draft','auto_eval'},set()),
 'retention.cleanup':('到期来源清理',{'account','source','lead','customer'},set()),
 'index.rebuild':('检索索引后台回填',set(),set()),
}


@dataclass(frozen=True,eq=False)
class SystemActor(Mapping):
    __hash__=object.__hash__
    __eq__=object.__eq__
    issuer:object=field(repr=False)
    epoch:str=field(repr=False)
    task:str
    account_id:str
    root_id:str
    revision:str
    delegate_id:str=''
    def __getitem__(self,key):
        values={'id':'system:'+self.task,'name':'系统任务 · '+TASKS.get(self.task,('本机维护',))[0],
                'role':'系统任务','accounts':(self.account_id,) if self.account_id else (), 'active':1}
        return values[key]
    def __iter__(self):return iter(('id','name','role','accounts','active'))
    def __len__(self):return 5


class SystemTasks:
    def __init__(self,core):self.core=core;self.store=core.store;self.epoch=uid();self.issued=weakref.WeakSet();self.index_cursor=0;self.local=threading.local()
    def rotate(self):self.epoch=uid();self.issued.clear()
    @staticmethod
    def is_actor(actor):return isinstance(actor,SystemActor)
    @contextmanager
    def using(self,db):
        previous=getattr(self.local,'db',None)
        self.local.db=db if db is not None else previous
        try:yield
        finally:self.local.db=previous
    @contextmanager
    def connection(self):
        current=getattr(self.local,'db',None)
        if current is not None:yield current
        else:
            with self.store.connect() as db:yield db
    def grant(self,account_id,task,db=None):
        if db is None:
            with self.connection() as connection:return self.grant(account_id,task,connection)
        row=db.execute('SELECT enabled,revision FROM system_grants WHERE account_id=? AND task=?',(account_id,task)).fetchone()
        return {'enabled':bool(row['enabled']),'version':row['revision']} if row else {'enabled':True,'version':'initial'}
    def issue(self,task,account_id,root_id='',delegate_id=''):
        if task not in TASKS:raise PermissionError('未知系统任务')
        grant=self.grant(account_id,task)
        actor=SystemActor(self,self.epoch,task,account_id,root_id,grant['version'],delegate_id)
        self.issued.add(actor)
        self.validate(actor)
        return actor
    def validate(self,actor):
        if not self.is_actor(actor) or actor not in self.issued or actor.issuer is not self or actor.epoch!=self.epoch:raise PermissionError('系统任务身份无效或已失效')
        if actor.task not in TASKS:raise PermissionError('未知系统任务')
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM records WHERE id=? AND kind='account'",(actor.account_id,)).fetchone():raise PermissionError('系统任务账号已不存在')
            grant=self.grant(actor.account_id,actor.task,db)
            if not grant['enabled'] or grant['version']!=actor.revision:raise PermissionError('系统任务权限已改变，请重新调度')
            if actor.task=='source.import':
                member=db.execute('SELECT role,accounts,active FROM users WHERE id=?',(actor.delegate_id,)).fetchone()
                if not member or not member['active'] or member['role'] not in ('所有者','运营') or (member['role']!='所有者' and actor.account_id not in json.loads(member['accounts'])):raise PermissionError('导入委托成员已失去来源写入权限')
                job=db.execute('SELECT account_id,owner_id FROM import_jobs WHERE id=?',(actor.root_id,)).fetchone()
                if not job or job['account_id']!=actor.account_id or job['owner_id']!=actor.delegate_id:raise PermissionError('导入委托已改变')
        return actor
    def require(self,actor,operation):
        self.validate(actor)
        allowed={actor.task}
        if actor.task=='conversation.evaluate':allowed.add('delivery.request')
        if operation not in allowed:raise PermissionError('系统任务无此操作权限')
    def read_kind(self,actor,kind):
        self.validate(actor)
        if kind not in TASKS[actor.task][1]:raise PermissionError('系统任务无此类数据读取权限')
    def write_kind(self,actor,kind):
        self.validate(actor)
        if kind not in TASKS[actor.task][2]:raise PermissionError('系统任务无此类业务写入权限')
    def validate_write(self,actor,kind,data,record_id,provenance,db):
        self.write_kind(actor,kind)
        if record_id:raise PermissionError('系统任务不能编辑现有业务记录')
        if actor.task=='source.import':
            if not provenance or provenance.get('job_id')!=actor.root_id or db is None:raise PermissionError('系统导入必须绑定当前批次行事务')
            job=db.execute('SELECT cursor,status FROM import_jobs WHERE id=?',(actor.root_id,)).fetchone()
            if not job or job['status']!='RUNNING' or provenance.get('row')!=job['cursor']+2:raise PermissionError('系统导入行检查点已改变')
        elif actor.task=='conversation.evaluate' and kind=='suppression':
            conv=self.store.get(actor.root_id)
            if not any(w in conv.get('question','') for w in ('不要联系','退订','别再联系')) or data.get('identity')!=conv.get('identity') or data.get('account_id')!=actor.account_id:
                raise PermissionError('系统客服只能登记当前会话的明确拒绝联系')
    def resource(self,actor,record):
        self.read_kind(actor,record['kind'])
        scope=record['id'] if record['kind']=='account' else record['account_id']
        if scope!=actor.account_id or record.get('secondary_account_id'):raise PermissionError('系统任务不能跨账号访问')
        if record['kind'] in ('account','faq','suppression'):return
        if actor.task in ('source.analyze','retention.cleanup'):
            if record['id']!=actor.root_id:raise PermissionError('系统任务只能访问当前来源')
        elif actor.task in ('conversation.evaluate','delivery.dispatch'):
            root=actor.root_id
            if actor.task=='delivery.dispatch':
                with self.store.connect() as db:job=db.execute('SELECT draft_id,account_id FROM delivery_jobs WHERE id=?',(root,)).fetchone()
                if not job or job['account_id']!=actor.account_id:raise PermissionError('发送任务已失效')
                draft=self.store.get(job['draft_id']);root=draft['conversation_id']
                if record['kind']=='draft' and record['id']!=draft['id']:raise PermissionError('只能访问当前待发草稿')
            if record['kind']=='conversation':valid=record['id']==root
            else:valid=record.get('conversation_id')==root
            if not valid:raise PermissionError('系统任务只能访问当前会话及其派生记录')
        elif actor.task=='source.import':
            if record.get('_import_job_id')!=actor.root_id:raise PermissionError('只能访问当前导入批次的来源')
    def list(self,user,account_id):
        self.core.owner(user);self.core.check_account(user,account_id)
        return [{'task':task,'name':details[0],**self.grant(account_id,task)} for task,details in TASKS.items()]
    def update(self,user,data):
        self.core.owner(user);self.core.access.reauthenticate(user,data.get('password',''))
        account_id=data.get('account_id');task=data.get('task')
        self.core.check_account(user,account_id)
        if task not in TASKS or not isinstance(data.get('enabled'),bool):raise ValueError('请选择有效任务和启用状态')
        with self.store.lock,self.store.connect() as db:
            old=self.grant(account_id,task,db)
            if data.get('version')!=old['version']:raise ValueError('任务权限已改变，请刷新后重试')
            db.execute('INSERT OR REPLACE INTO system_grants VALUES (?,?,?,?)',(account_id,task,int(data['enabled']),uid()))
            if data['enabled']:
                if task=='retention.cleanup':db.execute("DELETE FROM settings WHERE key='retention_last_run'")
                types={'source.analyze':('source.ingested.v1',),'conversation.evaluate':('conversation.recorded.v1','message.received.v1')}.get(task,())
                for event_type in types:
                    db.execute("UPDATE events SET status='PENDING' WHERE status='PAUSED' AND type=? AND aggregate_id IN (SELECT id FROM records WHERE account_id=?)",(event_type,account_id))
            self.store.log(user,'system_task.permission_changed',account_id,f'{task}; enabled={data["enabled"]}',db=db)
        return {'ok':True}
    def rebuild_indexes(self,limit=500):
        with self.store.connect() as db:accounts=[r[0] for r in db.execute("SELECT id FROM records WHERE kind='account' ORDER BY id")]
        if not accounts:return 0
        for _ in accounts:
            account=accounts[self.index_cursor%len(accounts)];self.index_cursor+=1
            try:actor=self.issue('index.rebuild',account);self.require(actor,'index.rebuild')
            except PermissionError:continue
            with self.store.lock:
                self.require(actor,'index.rebuild')
                count=self.store.query.rebuild(limit=limit,account_id=account)
            if count:return count
        return 0
    def check_job(self,actor,job):
        if not self.is_actor(actor):return
        self.validate(actor)
        if job['account_id']!=actor.account_id:raise PermissionError('系统任务不能访问其他账号发送队列')
        if actor.task=='delivery.dispatch' and job['id']==actor.root_id:return
        if actor.task=='conversation.evaluate':
            draft=self.store.get(job['draft_id'])
            if draft.get('automatic') is True and draft.get('conversation_id')==actor.root_id:return
        raise PermissionError('系统任务不能访问其他发送记录')
    def requester(self,actor):
        if self.is_actor(actor):
            self.require(actor,'delivery.request')
            return {'kind':'system','task':actor.task,'account_id':actor.account_id,'revision':actor.revision}
        return {'kind':'member','id':actor['id']}
    def check_requester(self,job):
        requester=job.get('requester',{})
        if requester.get('kind')=='member':
            member=self.core.current_user(requester.get('id'))
            self.core.writable(member,'conversation');self.core.check_account(member,job['account_id'])
            self.core.get(member,job['draft_id'])
        elif requester.get('kind')=='system' and requester.get('task')=='conversation.evaluate' and requester.get('account_id')==job['account_id']:
            grant=self.grant(job['account_id'],'conversation.evaluate')
            if not grant['enabled'] or grant['version']!=requester.get('revision'):raise PermissionError('自动任务提交权限已改变')
        else:raise PermissionError('旧待发记录缺少可验证提交人，请重新审核提交')
    def retention_source(self,actor):
        self.require(actor,'retention.cleanup');source=self.store.get(actor.root_id);self.resource(actor,source)
        if source['kind']!='source':raise PermissionError('系统留存任务只能清理来源链')
        policy=self.store.setting('policy')
        cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=int(policy.get('raw_retention_days',30)))).isoformat(timespec='seconds')
        if source.get('collected_at',source['created_at'])>=cutoff:raise PermissionError('来源未到期')
        with self.store.connect() as db:hit=db.execute('SELECT record_id FROM dedup WHERE key=?',('lead:'+source['id'],)).fetchone()
        if hit:
            lead=self.store.get(hit[0])
            if lead.get('status')=='已确认' or lead.get('customer_id'):raise PermissionError('已确认或已建客户的来源需人工复核留存')
        return source
