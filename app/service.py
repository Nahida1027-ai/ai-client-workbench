"""Application use-cases. All user actions pass through authorization here."""
import csv
from contextlib import nullcontext
import datetime as dt
import hashlib
import io
import json
import re
from urllib.parse import urlparse
from .store import uid, now
from .security import password_hash, password_verify, remote_json
from .privacy import mask_text
from .analysis import score_source, ai_extract, model_call, retrieve, terms


# field: label, control, required, options. Shared with the UI; validation stays on the server.
SCHEMAS = {
 'account': {'title':'账号中心','fields':{
  'name':['账号名称','text',True], 'platform':['平台','select',True,['B站','抖音']],
  'external_id':['经营账号ID','text',False], 'business_line':['业务线','text',True],
  'notes':['账号说明','textarea',False]}},
 'source': {'title':'来源与导入','fields':{
  'account_id':['经营账号','account',True], 'author_name':['作者昵称','text',False],
  'author_id':['稳定作者ID（未知可空）','text',False], 'source_type':['来源类型','select',True,['公开内容人工记录','自有内容咨询','主动咨询记录','官方导出']],
  'source_url':['原文链接（不会自动抓取）','url',False], 'external_id':['内容稳定ID','text',False],
  'content_text':['原文内容','textarea',True], 'occurred_at':['原文发生时间（带时区ISO格式）','text',False],
  'collection_basis':['合法来源与处理依据','textarea',True]}},
 'lead': {'title':'线索中心','fields':{}},
 'customer': {'title':'客户 CRM','fields':{
  'account_id':['经营账号','account',True],'name':['客户名称','text',True],
  'identity':['平台身份标识','text',False], 'need':['需求','textarea',True],
  'stage':['阶段','select',True,['待跟进','咨询中','方案或报价','成交','流失','暂缓']],
  'owner':['负责人','text',True],'contact':['自愿提供的联系方式','text',False],
  'contact_basis':['联系方式处理依据','textarea',False],'notes':['跟进备注','textarea',False]}},
 'conversation': {'title':'客服工作台','fields':{
  'account_id':['经营账号','account',True],'identity':['接收方平台ID','text',True],
  'name':['客户名称','text',True],'question':['咨询原文','textarea',True],
  'inbound_at':['咨询实际发生时间（未知可空，带时区ISO）','text',False],
  'basis':['服务记录依据','textarea',True]}},
 'knowledge': {'title':'知识库','fields':{
  'account_id':['适用账号','account',True],'title':['标题','text',True],
  'business_line':['业务线','text',True],'keywords':['关键词（逗号分隔）','text',False],
  'content':['知识正文','textarea',True],'source':['内容来源','text',True],
  'valid_until':['有效至（带时区ISO时间）','text',True]}},
 'fact': {'title':'标准事实','fields':{
  'account_id':['适用账号','account',True],'sku':['产品或服务SKU','text',True],
  'name':['事实名称','text',True],'value':['已核实内容或价格','text',True],
  'currency':['币种','text',False],'conditions':['适用条件','textarea',True],
  'valid_until':['有效至（带时区ISO时间）','text',True]}},
 'faq': {'title':'标准问答','fields':{
  'account_id':['适用账号','account',True],'question':['标准问题（精确匹配）','text',True],
  'answer':['已审核标准答案','textarea',True],'business_line':['业务线','text',True],
  'category':['适用范围','select',True,['产品说明','使用方法','服务流程']],
  'source':['答案依据','textarea',True],'valid_until':['有效至（带时区）','text',True]}},
 'auto_eval': {'title':'客服影子评测','fields':{}},
 'task': {'title':'跟进任务','fields':{
  'account_id':['经营账号','account',True],'title':['任务标题','text',True],
  'customer_id':['关联客户（可空）','customer',False],'owner':['负责人','text',True],
  'due_at':['到期时间（带时区ISO格式）','text',True],'notes':['说明','textarea',False]}},
 'deal': {'title':'成交记录','fields':{
  'account_id':['经营账号','account',True],'customer_id':['关联客户','customer',True],
  'amount':['金额','number',True],'currency':['币种','text',True],
  'evidence':['成交依据','textarea',True],'occurred_at':['成交时间（带时区ISO格式）','text',True]}},
 'cost': {'title':'成本登记','fields':{
  'account_id':['经营账号','account',True],'category':['类别','select',True,['平台','模型','运营人工','其他']],
  'amount':['实际金额','number',True],'currency':['币种','select',True,['CNY','USD','EUR','HKD','JPY']],
  'occurred_at':['发生时间（带时区ISO）','text',True],'evidence':['账单或核实依据','textarea',True]}},
 'activity': {'title':'客服时间线','fields':{}},
 'suppression': {'title':'禁止联系','fields':{
  'account_id':['经营账号','account',True],'identity':['接收方平台ID','text',True],
  'scope':['范围','select',True,['此账号所有用途','此账号营销用途']], 'reason':['拒绝或抑制原因','textarea',True]}},
 'discovery': {'title':'发现任务','fields':{
  'account_id':['经营账号','account',True],'title':['任务名称','text',True],
  'keywords':['已批准关键词（逗号分隔）','text',True],
  'approval_evidence':['平台批准范围证据','textarea',True], 'notes':['研究与任务说明','textarea',False]}},
 'capability': {'title':'能力验证','fields':{
  'account_id':['经营账号','account',True],
  'name':['能力','select',True,['账号授权','关键词视频搜索','关键词评论读取','评论回复','私信收取','私信发送','直播互动']],
  'official_status':['官方文档状态','select',True,['有文档','条件申请','暂停申请','未确认']],
  'application_status':['本应用状态','select',True,['未申请','审核中','已批准待测','被拒','已失效']],
  'scope':['官方scope','text',False],'doc_url':['官方文档URL','url',False],
  'evidence':['审批及核对证据','textarea',True]}},
 'rule': {'title':'自动化规则','fields':{
  'account_id':['适用账号','account',True],'title':['规则名称','text',True],
  'trigger':['触发条件','select',True,['确认A级线索','确认任意线索']],
  'action':['内部动作','select',True,['创建跟进任务']],
  'owner':['分配负责人','text',True],'due_minutes':['完成时限（分钟）','number',True]}},
 'draft': {'title':'客服草稿','fields':{}},
 'permission': {'title':'联系许可','fields':{}},
 'identity_link': {'title':'客户身份关联','fields':{}},
 'delivery': {'title':'发送队列','fields':{}},
 'model_run': {'title':'模型运行','fields':{}},
 'import_batch': {'title':'导入记录','fields':{}},
 'import_job': {'title':'后台导入任务','fields':{}},
}
READONLY = {'lead','draft','permission','model_run','import_batch','import_job','identity_link','delivery','auto_eval','activity'}
OWNER_KINDS = {'account','capability','rule'}
ROLES = ['所有者','运营','客服','知识管理员','审计只读']


def valid_time(value, label, required=False):
    if not value and not required:
        return ''
    try:
        date = dt.datetime.fromisoformat(value.replace('Z','+00:00'))
        if date.tzinfo is None:
            raise ValueError()
        return date.astimezone(dt.timezone.utc).isoformat(timespec='seconds')
    except (ValueError,AttributeError):
        raise ValueError(label+'须带时区，例如 2026-10-30T09:00:00+08:00') from None


class Service:
    def __init__(self,store):
        self.store = store
        from .maintenance import MaintenanceGate
        from .backups import BackupManager
        self.gate=MaintenanceGate()
        self.backups=BackupManager(self)
        from .backup_plan import BackupPlan
        self.backup_plan=BackupPlan(self)
        from .knowledge import KnowledgeEngine
        from .customers import CustomerLinks
        from .delivery import DeliveryEngine
        from .autocare import AutoCare
        from .imports import ImportEngine
        from .analytics import Analytics
        from .query import RecordQuery
        from .access import AccessControl
        from .system_tasks import SystemTasks
        self.systems=SystemTasks(self)
        from .assignments import Assignments
        self.assignments=Assignments(self)
        from .leadops import LeadOps
        self.leadops=LeadOps(self)
        self.knowledge=KnowledgeEngine(self)
        self.customer_links=CustomerLinks(self)
        self.delivery=DeliveryEngine(self)
        self.autocare=AutoCare(self)
        self.imports=ImportEngine(self)
        self.analytics=Analytics(self)
        self.records=RecordQuery(self)
        self.access=AccessControl(self)
        from .scoring import ScoringPolicies
        self.scoring=ScoringPolicies(self)
        from .douyin_oauth import DouyinOAuth
        self.douyin_oauth = DouyinOAuth(self)
        from .douyin_webhooks import DouyinWebhooks
        self.douyin_webhooks = DouyinWebhooks(self)
        from .events import EventEngine
        self.events=EventEngine(self)
        from .mfa import MFA
        self.mfa=MFA(self)

    def owner(self,user):
        if user['role']!='所有者':
            raise PermissionError('此操作需要所有者权限')

    def users(self):
        with self.store.connect() as db:
            users=[dict(r) for r in db.execute('SELECT id,name,role,accounts,active FROM users')]
        for user in users:user['permissions']=self.access.permissions(user['id'])
        return users

    def current_user(self,user_id):
        with self.store.connect() as db:
            row = db.execute('SELECT id,name,role,accounts,active FROM users WHERE id=?',(user_id,)).fetchone()
            if not row or not row['active']:
                raise PermissionError('成员已停用，请重新登录')
            user = dict(row)
            user['accounts']=json.loads(user['accounts'])
            return user

    def create_user(self,data,actor=None):
        if actor:
            self.owner(actor)
        with self.store.lock,self.store.connect() as db:
            count = db.execute('SELECT count(*) FROM users').fetchone()[0]
            if count and not actor:
                raise PermissionError('初始化已完成')
            role = '所有者' if not count else data.get('role','客服')
            if role not in ROLES:
                raise ValueError('角色无效')
            if count and role=='所有者':raise ValueError('普通成员创建入口不能增加所有者')
            name = str(data.get('name','')).strip()
            if not name or len(name)>50:
                raise ValueError('请输入1到50字的用户名')
            password = password_hash(data.get('password',''))
            accounts = data.get('accounts',[])
            if not isinstance(accounts,list):
                raise ValueError('账号权限必须为列表')
            user_id = uid()
            try:
                db.execute('INSERT INTO users VALUES (?,?,?,?,?,1)',(user_id,name,password,role,json.dumps(accounts)))
            except Exception:
                raise ValueError('用户名已存在或账户资料无效') from None
        self.store.log(actor or name,'user.created',user_id,role)
        return self.current_user(user_id)

    def authenticate(self,name,password,audit=True):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM users WHERE name=?',(name,)).fetchone()
        if not row or not row['active'] or not password_verify(password,row['password']):
            raise PermissionError('用户名或密码错误')
        user=self.current_user(row['id'])
        if audit:self.store.log(user,'login')
        return user

    def accounts(self,user):
        if self.systems.is_actor(user):
            self.systems.validate(user)
            return [user.account_id]
        if user['role'] not in ROLES:raise PermissionError('无效成员角色')
        return None if user['role']=='所有者' else user['accounts']

    def check_account(self,user,account_id):
        if not account_id:
            raise ValueError('请选择经营账号')
        with self.systems.connection() as db:account=self.store.get(account_id,db)
        if account['kind']!='account':
            raise ValueError('无效的经营账号')
        if self.accounts(user) is not None and account_id not in user['accounts']:
            raise PermissionError('无此账号的数据权限')
        return account

    def get(self,user,record_id):
        record=self.store.get(record_id)
        if self.systems.is_actor(user):self.systems.resource(user,record)
        self.access.read_kind(user,record['kind'])
        scope=record['id'] if record['kind']=='account' else record['account_id']
        if scope:
            self.check_account(user,scope)
        elif user['role']!='所有者':
            raise PermissionError('此记录没有可访问的账号范围')
        if record.get('secondary_account_id'):
            self.check_account(user,record['secondary_account_id'])
        return self.redact(user,record)

    def redact(self,user,record):
        self.assignments.check(user,record)
        if user['role']!='审计只读':
            return record
        allowed={'id','kind','account_id','version','created_at','updated_at','status','score','grade','test_status','official_status','application_status','verification','total','progress','valid','accepted','created','duplicates','errors_count'}
        result={k:v for k,v in record.items() if k in allowed}
        if record['kind']=='account':
            result.update({k:record[k] for k in ('name','platform','business_line','scope','expires_at') if k in record})
        else:result['name']='审计模式：业务内容已隐藏'
        return result

    def public_response(self,user,value):
        from .privacy import public_record
        if isinstance(value,list):return [self.public_response(user,item) for item in value]
        if isinstance(value,dict):
            if isinstance(value.get('kind'),str) and value['kind'] in SCHEMAS and value.get('id'):return self.assignments.public(user,public_record(self.redact(user,value)))
            return {key:self.public_response(user,item) for key,item in value.items()}
        return value

    def writable(self,user,kind):
        if self.systems.is_actor(user):return self.systems.write_kind(user,kind)
        if user['role'] not in ROLES:raise PermissionError('无效成员角色')
        if kind not in SCHEMAS or kind in READONLY:
            raise PermissionError('该数据由业务流程生成，不能直接修改')
        role=user['role']
        if role=='审计只读':
            raise PermissionError('当前为只读权限')
        if kind in OWNER_KINDS:
            self.owner(user)
        if role=='知识管理员' and kind not in ('knowledge','fact','faq'):
            raise PermissionError('知识管理员仅可维护知识和事实')
        if role=='客服' and kind in ('knowledge','fact','faq','source','rule','discovery','capability','cost'):
            raise PermissionError('当前角色无此修改权限')

    def list(self,user,kind,limit=None):
        if self.systems.is_actor(user) and kind not in ('account','faq','suppression'):raise PermissionError('系统任务不能浏览整类业务数据')
        self.access.read_kind(user,kind)
        if kind not in SCHEMAS:
            raise ValueError('未知数据类型')
        if kind=='delivery':return self.delivery.list(user)
        if kind=='import_job':return self.imports.list(user)
        if kind=='account':
            rows=self.store.list(kind)
            return rows if self.accounts(user) is None else [r for r in rows if r['id'] in user['accounts']]
        if self.assignments.care(user) and kind in ('conversation','draft','activity','auto_eval'):
            from itertools import islice
            return list(islice(self.records.iter_all(user,kind),limit))
        records=self.store.list(kind,self.accounts(user),limit=limit)
        if self.accounts(user) is not None:
            records=[r for r in records if not r.get('secondary_account_id') or r['secondary_account_id'] in user['accounts']]
        return [self.redact(user,r) for r in records]

    def save(self,user,kind,data,record_id=None,version=None,provenance=None,db=None):
        with self.store.lock,self.systems.using(db):
            if not self.systems.is_actor(user):user=self.current_user(user['id'])
            return self._save(user,kind,data,record_id,version,provenance,db)

    def _save(self,user,kind,data,record_id=None,version=None,provenance=None,db=None):
        if self.systems.is_actor(user):self.systems.validate_write(user,kind,data,record_id,provenance,db)
        if db is not None and kind!='source':raise ValueError('内部逐行事务仅用于来源记录')
        self.writable(user,kind)
        fields=SCHEMAS[kind]['fields']
        clean={}
        for key,field in fields.items():
            value=data.get(key,'')
            if field[2] and not str(value).strip():
                raise ValueError('请填写'+field[0])
            if len(str(value))>(600000 if kind=='knowledge' and key=='content' else 30000):
                raise ValueError(field[0]+'过长')
            if field[1]=='select' and value not in field[3]:
                raise ValueError(field[0]+'选项无效')
            if field[1]=='number':
                try:
                    value=float(value)
                    if not 0<=value<=1e12:
                        raise ValueError()
                except (ValueError,TypeError):
                    raise ValueError(field[0]+'须为有效非负数') from None
            if field[1]=='url' and value:
                p=urlparse(value)
                if p.scheme not in ('https','http') or not p.hostname or p.username:
                    raise ValueError('请输入有效HTTP或HTTPS链接')
            if key in ('valid_until','due_at','occurred_at','inbound_at'):
                value=valid_time(value,field[0],field[2])
            clean[key]=value
        old=self.get(user,record_id) if record_id else {}
        if old:
            from .privacy import preserve_masked
            preserve_masked(old,clean)
        account_id=old.get('account_id','') if kind=='account' else clean.pop('account_id','')
        if kind!='account':
            self.check_account(user,account_id)
        if old and old['account_id']!=account_id:
            raise ValueError('已有记录不能迁移到另一个账号，请新建记录')
        if kind=='suppression':
            self.assignments.check_identity(user,account_id,clean['identity'])
            if old and self.assignments.care(user):raise PermissionError('客服只能新增禁止联系记录，已有记录由运营或所有者核对修改')
            if old and old['identity']!=clean['identity']:raise ValueError('已有禁止联系记录不能改换接收对象，请另建记录')
        if kind=='account':
            clean.update(status=old.get('status','仅登记'),grant_version=old.get('grant_version',1))
            if old.get('platform')!=clean.get('platform') and old:
                raise ValueError('已登记账号不能改变平台')
        if kind in ('knowledge','fact','faq'):
            clean.update(status='草稿',revision=old.get('revision',0)+1)
        if kind=='source':
            if record_id:
                raise ValueError('原始来源不可改写，请录入更正后的新证据')
            clean['collected_at']=now()
            if provenance:
                clean['_import_job_id']=provenance['job_id'];clean['_import_row']=provenance['row']
            identity_scope=account_id+'|'+clean.get('author_id','')
            key=account_id+'|'+(clean.get('external_id') or hashlib.sha256((identity_scope+clean['content_text']+clean.get('occurred_at','')).encode()).hexdigest())
            with self.store.lock,(nullcontext(db) if db is not None else self.store.connect()) as transaction:
                hit=transaction.execute('SELECT record_id FROM dedup WHERE key=?',('source:'+key,)).fetchone()
                if hit:
                    return dict(self.store.get(hit[0],transaction),_duplicate=True)
                saved=self.store.put(kind,clean,account_id,db=transaction)
                transaction.execute('INSERT INTO dedup VALUES (?,?)',('source:'+key,saved['id']))
                self.store.event('source.ingested.v1',saved['id'],db=transaction)
        else:
            if kind=='customer':
                if old:
                    action=data.get('contact_action','keep')
                    if action=='keep':clean.update(contact=old.get('contact',''),contact_basis=old.get('contact_basis',''))
                    elif action=='clear':clean.update(contact='',contact_basis='')
                    elif action!='set':raise ValueError('请选择保持、更新或清除联系方式')
                    elif '***' in str(data.get('contact','')):raise ValueError('更新联系方式时请重新填写完整内容，不能保存脱敏掩码')
                if old.get('source_lead_id'):clean['source_lead_id']=old['source_lead_id']
                if clean.get('contact') and not clean.get('contact_basis'):
                    raise ValueError('保存联系方式必须填写处理依据')
                if clean.get('contact') and not old and '***' in clean['contact']:raise ValueError('请填写完整联系方式，不能保存展示掩码')
                if old and old.get('stage')!=clean.get('stage'):
                    clean['history']=old.get('history',[])+[{'at':now(),'from':old.get('stage'),'to':clean['stage'],'by':user['name']}]
                else:
                    clean['history']=old.get('history',[])
            if kind=='conversation':
                clean.update(mode=old.get('mode','辅助'),control_version=old.get('control_version',1),origin='人工记录')
                if old and self.assignments.care(user) and clean['identity']!=old['identity']:
                    raise PermissionError('已有会话的平台用户标识只能由运营或所有者核对修改')
                with self.store.connect() as transaction:
                    saved=self.store.put(kind,clean,account_id,record_id,version,db=transaction)
                    if not old:self.assignments.initial(user,saved,transaction)
                    self.store.event('conversation.recorded.v1',saved['id'],db=transaction)
                    if not old or clean.get('question')!=old.get('question') or clean.get('inbound_at')!=old.get('inbound_at',''):
                        self.store.put('activity',{'name':clean['name'],'conversation_id':saved['id'],'type':'入站咨询','direction':'inbound',
                          'content':clean['question'],'occurred_at':clean.get('inbound_at',''),'origin':'人工记录','recorded_by':user['name']},account_id,db=transaction)
                    self.store.log(user,kind+'.saved',saved['id'],db=transaction)
                return saved
            if kind in ('task','discovery'):
                clean['status']=old.get('status','待处理' if kind=='task' else '未连接官方接口')
            if kind=='capability':
                clean['test_status']='未实测'
            if kind=='rule':
                clean['enabled']=old.get('enabled',False)
                if clean['due_minutes']<1:
                    raise ValueError('任务时限至少1分钟')
            if kind=='deal':
                customer=self.get(user,clean['customer_id'])
                if customer['kind']!='customer' or customer['account_id']!=account_id:
                    raise ValueError('成交客户必须属于相同账号')
                clean['verification']='人工登记'
            if kind=='task' and clean.get('customer_id'):
                customer=self.get(user,clean['customer_id'])
                if customer['kind']!='customer' or customer['account_id']!=account_id:
                    raise ValueError('关联客户必须属于相同账号')
            saved=self.store.put(kind,clean,account_id,record_id,version)
        if kind=='suppression':self.delivery.cancel(account_id,clean['identity'],'接收方已禁止联系')
        if kind=='conversation':self.store.event('conversation.recorded.v1',saved['id'])
        if kind=='conversation' and (not old or clean.get('question')!=old.get('question') or clean.get('inbound_at')!=old.get('inbound_at','')):
            self.store.put('activity',{'name':clean['name'],'conversation_id':saved['id'],'type':'入站咨询','direction':'inbound',
                'content':clean['question'],'occurred_at':clean.get('inbound_at',''),'origin':'人工记录','recorded_by':user['name']},account_id)
        self.store.log(user,kind+'.saved',saved['id'],db=db)
        return saved

    def analyze(self,user,record_id,remote=False):
        if self.systems.is_actor(user):
            self.systems.require(user,'source.analyze')
            if remote:raise PermissionError('后台规则评分不能调用远程模型')
        else:
            user=self.current_user(user['id'])
            if user['role'] not in ('所有者','运营'):raise PermissionError('需要运营或所有者权限')
        source=self.get(user,record_id)
        if source['kind']!='source':
            raise ValueError('请选择来源记录')
        snapshot=self.scoring.snapshot(source['account_id'])
        business=snapshot['config']
        result=self.scoring.score(source,snapshot)
        if remote:
            result.update(ai_extract(self.store,source,business))
            if not result.get('is_author_own_need') or result.get('risk_flags'):
                result['grade']='B' if result['score']>=50 else result['grade']
                result['confidence']='需人工确认归属或风险'
        with self.store.lock,self.store.connect() as db:
            if not self.systems.is_actor(user):
                user=self.current_user(user['id'])
                if user['role'] not in ('所有者','运营'):raise PermissionError('评分期间成员权限已改变')
                self.check_account(user,source['account_id'])
            current_source=self.store.get(record_id,db)
            if current_source['version']!=source['version'] or current_source['account_id']!=source['account_id']:
                raise ValueError('来源已改变，请按当前原文重新评分')
            current_policy=self.scoring.snapshot(source['account_id'],db)
            if current_policy!=snapshot:raise ValueError('生效评分规则已改变，请重新评分')
            effect_key=self.events.effect_key(user,record_id,db)
            if effect_key:
                effect=db.execute('SELECT record_id FROM dedup WHERE key=?',(effect_key,)).fetchone()
                if effect:return self.store.get(effect[0],db)
            existing=db.execute('SELECT record_id FROM dedup WHERE key=?',('lead:'+record_id,)).fetchone()
            old=self.store.get(existing[0],db) if existing else {}
            return self._save_lead_score(db, user, current_source, result, old, effect_key)

    def _save_lead_score(self, db, user, source, result, old, effect_key=None):
        """Persist an evaluated source under the caller's lock and transaction."""
        if self.systems.is_actor(user):
            with self.systems.using(db):
                self.systems.require(user, 'source.analyze')
                self.systems.resource(user, source)
        account_id = source['account_id']
        source_id = source['id']
        if old and (old['kind'] != 'lead' or old['account_id'] != account_id or old.get('source_id') != source_id):
            raise ValueError('线索与来源关联不一致')
        result.update(source_id=source_id, name=source.get('author_name') or '身份未知',
                      identity=source.get('author_id', ''), status=old.get('status', '待复核'),
                      owner=old.get('owner', '待分配' if self.systems.is_actor(user) else user['name']),
                      review=old.get('review', ''), customer_id=old.get('customer_id', ''),
                      confirmed_at=old.get('confirmed_at', ''), review_history=old.get('review_history', []))
        for field in ('owner_id', 'owner_revision', 'tags', 'work_history'):
            if field in old:
                result[field] = old[field]
        entry = {'at': result['evaluated_at'], 'score': result['score'], 'mode': result['analysis_mode'],
                 'rule_revision': result['rule_revision'], 'rule_version': result['rule_version'],
                 'components': result['components'], 'model_version': result.get('model_version', '')}
        if result.get('refresh_reason'):
            entry['refresh_reason'] = result['refresh_reason']
        result['score_history'] = old.get('score_history', [])[-19:] + [entry]
        saved = self.store.put('lead', result, account_id, old.get('id'), old.get('version'), db)
        self.scoring.record(db, saved, source)
        db.execute('INSERT OR REPLACE INTO dedup VALUES (?,?)', ('lead:' + source_id, saved['id']))
        if effect_key:
            db.execute('INSERT INTO dedup VALUES (?,?)', (effect_key, saved['id']))
        self.store.event('lead.scored.v1', saved['id'], db=db)
        self.store.log(user, 'lead.analyzed', saved['id'], result.get('refresh_reason') or result['analysis_mode'], db=db)
        return saved

    def action(self,user,name,record_id='',data=None):
        if name in ('draft','draft_ai','analyze_ai'):return self._action(user,name,record_id,data)
        with self.store.lock:
            if not self.systems.is_actor(user):user=self.current_user(user['id'])
            return self._action(user,name,record_id,data)

    def _action(self,user,name,record_id='',data=None):
        if self.systems.is_actor(user):raise PermissionError('系统任务不能调用交互业务动作')
        data=data or {}
        record=self.get(user,record_id) if record_id else None
        if name in ('analyze','analyze_ai'):
            return self.analyze(user,record_id,name=='analyze_ai')
        if user['role']=='审计只读':
            raise PermissionError('当前为只读权限')
        if name=='review':
            if user['role'] not in ('所有者','运营') or record['kind']!='lead':
                raise PermissionError('需要运营权限及线索记录')
            status=data.get('status')
            if status not in ('已确认','已排除','待复核') or not data.get('reason'):
                raise ValueError('请选择有效结论并填写理由')
            with self.store.connect() as transaction:result=self.leadops.review(user,record,status,data['reason'],transaction)
        elif name=='to_customer':
            if record['kind']!='lead' or record['status']!='已确认':
                raise ValueError('仅已确认线索可转为客户')
            self.writable(user,'customer')
            if record.get('customer_id'):
                return self.get(user,record['customer_id'])
            with self.store.lock,self.store.connect() as db:
                current=self.store.get(record_id,db)
                if current.get('customer_id'):
                    return self.store.get(current['customer_id'],db)
                result=self.store.put('customer',{'name':record['name'],'identity':record['identity'],'need':record['summary'],
                    'stage':'待跟进','owner':record['owner'],'source_lead_id':record_id,'history':[]},record['account_id'],db=db)
                current['customer_id']=result['id']
                self.store.put('lead',current,current['account_id'],record_id,current['version'],db)
        elif name in ('publish','archive'):
            self.owner(user)
            if record['kind'] not in ('knowledge','fact','faq'):
                raise ValueError('请选择知识或标准事实')
            if name=='publish' and record['valid_until']<=now():
                raise ValueError('内容已过期，不能发布')
            record.update(status='已发布' if name=='publish' else '已归档',reviewed_by=user['name'])
            result=self.store.put(record['kind'],record,record['account_id'],record_id,record['version'])
            if name=='publish':self.knowledge.index(result)
        elif name in ('takeover','release'):
            if record['kind']!='conversation':
                raise ValueError('请选择会话')
            self.writable(user,'conversation')
            with self.store.lock:
                current=self.store.get(record_id)
                current.update(mode='人工接管' if name=='takeover' else '辅助',control_version=current['control_version']+1)
                result=self.store.put('conversation',current,current['account_id'],record_id,current['version'])
            if name=='takeover':self.delivery.cancel(record['account_id'],record['identity'],'人工已接管会话')
        elif name in ('draft','draft_ai'):
            return self.create_draft(user,record,name=='draft_ai')
        elif name=='send':
            job=self.delivery.request(user,record_id,data.get('idempotency_key',''),data.get('purpose','service_reply'))
            if job['status']=='BLOCKED':raise ValueError('发送被阻断：'+'；'.join(job['reasons']))
            return job
        elif name=='approve_draft':
            self.writable(user,'conversation')
            if record['kind']!='draft' or not str(data.get('reason','')).strip():raise ValueError('请选择草稿并填写审核理由')
            conv=self.get(user,record['conversation_id'])
            if conv['control_version']!=record['control_version']:raise ValueError('会话控制版本已改变，请重新生成草稿')
            text=str(data.get('text',record['text'])).strip()
            from .privacy import public_record
            if public_record(record).get('text')!=record['text'] and '***' in text:
                raise ValueError('不能把展示掩码作为对客回复，请按用途核对完整内容或删除联系片段后再审核')
            if not text or len(text)>5000:raise ValueError('草稿正文需为1至5000字')
            record.update(text=text,status='已审核',approved_by=user['name'],approval_reason=data['reason'],approved_at=now())
            result=self.store.put('draft',record,record['account_id'],record_id,record['version'])
        elif name=='complete':
            if record['kind']!='task':
                raise ValueError('请选择任务')
            self.writable(user,'task')
            record['status']='已完成'
            result=self.store.put('task',record,record['account_id'],record_id,record['version'])
        elif name=='toggle_rule':
            self.owner(user)
            if record['kind']!='rule':
                raise ValueError('请选择规则')
            record['enabled']=not record.get('enabled',False)
            result=self.store.put('rule',record,record['account_id'],record_id,record['version'])
        elif name=='revoke':
            self.owner(user)
            if record['kind']!='account':
                raise ValueError('请选择账号')
            with self.store.lock, self.store.connect() as db:
                self.store.secret('token:' + record_id, '', db=db)
                self.store.secret('oauth:' + record_id, '', db=db)
                record.update(status='本地已断开', grant_version=record.get('grant_version', 1) + 1, scope='', expires_at='')
                result = self.store.put('account', record, '', record_id, record['version'], db)
                self.delivery.cancel(record_id, None, '账号本地授权已断开', db=db)
        elif name=='delete':
            self.owner(user)
            return self.delete_record(user,record)
        else:
            raise ValueError('未支持的操作')
        self.store.log(user,name,record_id)
        return result

    def apply_rules(self,user,lead,db=None):
        for rule in self.list(user,'rule'):
            if rule['account_id']!=lead['account_id'] or not rule.get('enabled'):
                continue
            if rule['trigger']=='确认A级线索' and lead['grade']!='A':
                continue
            key='rule:'+rule['id']+':'+lead['id']
            with self.store.lock,(nullcontext(db) if db is not None else self.store.connect()) as transaction:
                if transaction.execute('SELECT 1 FROM dedup WHERE key=?',(key,)).fetchone():
                    continue
                due=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=rule['due_minutes'])).isoformat(timespec='seconds')
                task=self.store.put('task',{'title':rule['title']+' · '+lead['name'],'owner':rule['owner'],
                      'due_at':due,'status':'待处理','lead_id':lead['id'],'notes':'规则创建的内部任务，不会自动触达客户'},lead['account_id'],db=transaction)
                transaction.execute('INSERT INTO dedup VALUES (?,?)',(key,task['id']))

    def create_draft(self,user,conv,remote=False):
        self.writable(user,'conversation')
        with self.store.lock:
            if not self.systems.is_actor(user):user=self.current_user(user['id'])
            conv=self.get(user,conv['id'])
        if conv['kind']!='conversation':
            raise ValueError('请选择会话')
        account=self.store.get(conv['account_id'])
        relevant=self.knowledge.search(user,conv['account_id'],conv['question'])
        risks=bool(re.search('退款|投诉|合同|验证码|密码|银行卡|身份证|真人|转人工',conv['question']))
        text='当前没有足够的已审核资料，请转人工核实后回复。'
        references=[{'id':d['id'],'version':d['version'],'title':d['title'],'chunk_id':d['chunk_id'],'part':d['part'],'quote':d['content']} for d in relevant]
        if relevant:
            text='您好，以下是相关服务资料，请人工确认后回复：\n'+ '\n\n'.join(d['content'][:700] for d in relevant[:3])
        if remote and relevant and not risks:
            response=model_call(self.store,'customer_draft',{'task':'仅根据所提供知识回答咨询。输出answer、knowledge_ids、needs_human。无依据或涉及报价承诺时转人工。',
                    'question':mask_text(conv['question']),'knowledge':[{'id':d['id'],'content':d['content']} for d in relevant]})
            ids=response.get('knowledge_ids',[])
            if not ids or not isinstance(ids,list) or not set(ids)<=set(d['id'] for d in relevant):
                raise ValueError('模型未引用可用知识，已转人工')
            text=str(response.get('answer') or '')[:5000]
            if not text:
                raise ValueError('模型回复为空')
            risks=risks or response.get('needs_human') is not False
        if risks:
            text='【需要人工接管】\n'+text
        with self.store.lock:
            if not self.systems.is_actor(user):user=self.current_user(user['id'])
            self.writable(user,'conversation');latest=self.get(user,conv['id'])
            if latest['version']!=conv['version'] or latest['control_version']!=conv['control_version']:
                raise ValueError('会话内容或处理权限已改变，请重新生成草稿')
            result=self.store.put('draft',{'name':conv['name'],'conversation_id':conv['id'],'text':text,
                      'knowledge_refs':references,'control_version':conv['control_version'],'status':'待人工审核',
                      'mode':'远程AI' if remote and relevant and not risks else '本地资料检索','requires_human':True},conv['account_id'])
            self.store.log(user,'draft.created',result['id'])
        return result

    def delivery_reasons(self,user,draft):
        return self.delivery.reasons(user,draft)

    def import_csv(self,user,text,account_id,basis,commit=False):
        self.writable(user,'source')
        self.check_account(user,account_id)
        if not basis.strip():
            raise ValueError('请填写本批次合法来源与处理依据')
        if len(text.encode('utf8'))>10*1024*1024:
            raise ValueError('文件不能超过10MB')
        try:
            rows=list(csv.DictReader(io.StringIO(text.lstrip('\ufeff'))))
        except csv.Error:
            raise ValueError('CSV格式错误') from None
        if not rows or len(rows)>10000:
            raise ValueError('每批导入1至10000行')
        preview=[]
        for n,row in enumerate(rows,2):
            errors=[]
            if not row.get('content_text','').strip():
                errors.append('content_text为空')
            if row.get('occurred_at'):
                try:
                    valid_time(row['occurred_at'],'原文时间')
                except ValueError as exc:
                    errors.append(str(exc))
            preview.append({'line':n,'content':row.get('content_text','')[:100],'errors':errors})
        if not commit:
            return {'rows':len(rows),'valid':sum(not r['errors'] for r in preview),'preview':preview,'sha256':hashlib.sha256(text.encode()).hexdigest()}
        report=[]
        created=[]
        for n,row in enumerate(rows):
            if preview[n]['errors']:
                report.append(preview[n])
                continue
            item={k:row.get(k,'') for k in SCHEMAS['source']['fields']}
            item.update(account_id=account_id,source_type=row.get('source_type') or '官方导出',collection_basis=row.get('collection_basis') or basis)
            try:
                saved=self.save(user,'source',item)
                created.append(saved['id'])
            except (ValueError,PermissionError) as exc:
                report.append({'line':n+2,'errors':[str(exc)]})
        batch=self.store.put('import_batch',{'name':'CSV导入','total':len(rows),'accepted':len(created),'errors':report,
                 'source_ids':list(dict.fromkeys(created)),'basis':basis,'file_sha256':hashlib.sha256(text.encode()).hexdigest()},account_id)
        self.store.log(user,'import.completed',batch['id'],f'{len(created)}/{len(rows)}')
        return batch

    def delete_record(self,user,record):
        with self.store.lock:return self._delete_record_locked(user,record)

    def _delete_record_locked(self,user,record):
        # Remove descendants and dedup references, not merely hide an item from the UI.
        system=self.systems.is_actor(user)
        if system:
            current=self.systems.retention_source(user)
            if record['id']!=current['id']:raise PermissionError('系统清理目标不匹配')
            record=current
        else:self.owner(user)
        if record['kind']=='account':
            raise ValueError('账号请先断开；账号及其数据删除请使用设置中的账号清理功能')
        ids={record['id']}
        rows=[]
        for kind in SCHEMAS:
            if kind in ('delivery','import_job'):continue
            rows.extend(self.store.list(kind,[user.account_id] if system else None))
        changed=True
        while changed:
            changed=False
            for row in rows:
                refs=[row.get(k) for k in ('source_id','source_lead_id','customer_id','conversation_id','lead_id','left_customer_id','right_customer_id','faq_id','auto_eval_id','draft_id')]
                refs += [r.get('id') for r in row.get('knowledge_refs',[])]
                if row['id'] not in ids and any(ref in ids for ref in refs):
                    ids.add(row['id']);changed=True
        self.backups.remember_deletion(ids)
        with self.store.lock,self.store.connect() as db:
            from .imports import purge_jobs
            scopes={row['account_id'] for row in rows if row['id'] in ids and row['kind'] in ('source','lead','customer','conversation')}
            purge_jobs(db,ids,scopes)
            with self.imports.cache_lock:self.imports.cache.clear()
            for rid in ids:
                self.store.query.remove(db,rid)
                db.execute('DELETE FROM records WHERE id=?',(rid,))
                db.execute('DELETE FROM dedup WHERE record_id=?',(rid,))
                self.store.delete_events(db,rid)
                db.execute('DELETE FROM record_versions WHERE id=?',(rid,))
                db.execute('DELETE FROM knowledge_chunks WHERE doc_id=?',(rid,))
                self.delivery.privacy_delete_jobs(db,rid)
        self.store.log(user,'privacy.deleted',record['id'],f'记录及依赖项 {len(ids)} 条；历史备份需按留存政策销毁',account_id=record['account_id'])
        return {'deleted':len(ids)}

    def settings(self,user,data=None):
        if data is None:
            if user['role']!='所有者':
                return {'business':{'name':self.store.setting('business').get('name')},'policy':{'paused':self.store.setting('policy').get('paused',True)}}
            return {'business':self.store.setting('business'),'model':self.store.setting('model'),
                    'policy':self.store.setting('policy'),'model_key_set':bool(self.store.secret('model_key')),
                    'embedding':self.store.setting('embedding'),'reranker':self.store.setting('reranker'),
                    'embedding_key_set':bool(self.store.secret('embedding_key')),'reranker_key_set':bool(self.store.secret('reranker_key')),
                    'data_directory':str(self.store.directory),'model_budget':self.store.setting('model_budget')}
        self.owner(user)
        for auxiliary in ('embedding','reranker'):
            if auxiliary not in data:continue
            supplied=data[auxiliary]
            if not isinstance(supplied,dict):raise ValueError('模型配置格式无效')
            endpoint=str(supplied.get('url','')).strip();name=str(supplied.get('name','')).strip()
            parsed=urlparse(endpoint)
            if endpoint and (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment):raise ValueError('模型地址须为无用户名密码的HTTPS地址')
            if supplied.get('enabled') and (not endpoint or not name):raise ValueError('启用模型前请填写完整地址与模型名称')
            limit=int(supplied.get('daily_limit',100))
            if not 1<=limit<=100000:raise ValueError('模型每日请求预算需在1至100000之间')
            threshold=float(supplied.get('min_similarity',0.65))
            if not 0.05<=threshold<=1:raise ValueError('语义相似度门槛需在0.05至1之间')
            old=self.store.setting(auxiliary)
            changed=old.get('url')!=endpoint or old.get('name')!=name or bool(data.get(auxiliary+'_key'))
            cfg={'url':endpoint,'name':name,'enabled':supplied.get('enabled') is True,'daily_limit':limit,
                 'min_similarity':threshold,'revision':uid() if changed else old.get('revision',uid())}
            self.store.setting(auxiliary,cfg)
            if data.get(auxiliary+'_key'):self.store.secret(auxiliary+'_key',str(data[auxiliary+'_key']))
        for key in ('business','model','policy'):
            if key in data:
                value=data[key]
                if not isinstance(value,dict):
                    raise ValueError('设置格式无效')
                if key=='model':
                    if not 1<=int(value.get('daily_limit',100))<=100000:
                        raise ValueError('模型每日请求数需在1至100000之间')
                    if value.get('url') and urlparse(value['url']).scheme!='https':
                        raise ValueError('模型地址必须使用HTTPS')
                if key=='policy':
                    # Cannot enable a missing production adapter by editing a config JSON.
                    value['paused']=True
                    for k in ('raw_retention_days','audit_retention_days'):
                        if not 1<=int(value.get(k,30))<=3650:
                            raise ValueError('留存天数需在1至3650之间')
                self.store.setting(key,value)
        if data.get('model_key'):
            self.store.secret('model_key',str(data['model_key']))
        self.store.log(user,'settings.updated')
        return self.settings(user)

    def statistics(self,user):
        self.access.read_kind(user,'lead')
        return self.records.summary(user)

    def _legacy_statistics(self,user):
        leads=self.list(user,'lead');customers=self.list(user,'customer');tasks=self.store.list('task',self.accounts(user))
        deals=self.store.list('deal',self.accounts(user))
        reviewed=[r for r in leads if r['status'] in ('已确认','已排除') and r['grade']=='A']
        confirmed=sum(r['status']=='已确认' for r in reviewed)
        by_platform={p:0 for p in ('B站','抖音')}
        accounts={a['id']:a for a in self.list(user,'account')}
        for lead in leads:
            platform=accounts.get(lead['account_id'],{}).get('platform')
            if platform in by_platform:by_platform[platform]+=1
        currency={}
        for deal in deals:
            code=deal.get('currency','未知')
            currency[code]=round(currency.get(code,0)+deal['amount'],2)
        return {'accounts':len(accounts),'sources':len(self.list(user,'source')),'leads':len(leads),
         'pending':sum(r['status']=='待复核' for r in leads),'confirmed':sum(r['status']=='已确认' for r in leads),
         'customers':len(customers),'tasks_open':sum(t.get('status')!='已完成' for t in tasks),
         'overdue':sum(t.get('status')!='已完成' and t['due_at']<now() for t in tasks),
         'a_precision':round(confirmed/len(reviewed)*100,1) if reviewed else None,'a_reviewed':len(reviewed),
         'deals':len(deals),'revenue_by_currency':currency,'platforms':by_platform,
         'allowed_contacts':0,'delivery':'未连接：不可获知送达或已读','coverage':'仅覆盖人工录入与合法导入数据'}

    def oauth_start(self, user, account_id, data):
        return self.douyin_oauth.start(user, account_id, data)

    def oauth_finish(self, user, account_id, data):
        return self.douyin_oauth.finish(user, account_id, data, request=remote_json)

    def retention_cleanup(self):
        """Delete expired unconfirmed source chains; preserve confirmed active opportunities."""
        policy=self.store.setting('policy')
        cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=int(policy.get('raw_retention_days',30)))).isoformat(timespec='seconds')
        removed=0
        self.imports.expire()
        with self.store.connect() as db:account_ids=[r[0] for r in db.execute("SELECT id FROM records WHERE kind='account'")]
        for account_id in account_ids:
            if not self.systems.grant(account_id,'retention.cleanup')['enabled']:continue
            leads=self.store.list('lead',[account_id]);confirmed={r['source_id'] for r in leads if r.get('status')=='已确认' or r.get('customer_id')}
            for source in self.store.iter_records('source',[account_id]):
                if source.get('collected_at',source['created_at'])<cutoff and source['id'] not in confirmed:
                    try:
                        actor=self.systems.issue('retention.cleanup',account_id,source['id'])
                        removed+=self.delete_record(actor,source)['deleted']
                    except (PermissionError,ValueError):continue
        audit_cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=int(policy.get('audit_retention_days',180)))).isoformat(timespec='seconds')
        with self.store.connect() as db:
            db.execute('DELETE FROM audit WHERE time<?', (audit_cutoff,))
            db.execute("UPDATE douyin_inbox SET payload='' WHERE received_at<? AND payload!=''", (cutoff,))
            db.execute('DELETE FROM douyin_inbox WHERE received_at<?', (audit_cutoff,))
        self.backup_plan.cleanup()
        self.store.setting('retention_last_run',{'day':now()[:10],'at':now(),'removed':removed})
        return {'removed':removed}
