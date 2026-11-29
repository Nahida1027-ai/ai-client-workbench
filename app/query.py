"""Account-filtered keyset queries and keyed substring indexes over encrypted records."""
import base64
from contextlib import ExitStack
import hashlib
import hmac
import json
import secrets
import time
import unicodedata
from .security import protect,unprotect
from .privacy import public_record

SEARCH_FIELDS={'name','title','author_name','author_id','identity','external_id','content_text','source_type','source_url',
 'collection_basis','summary','need','owner','contact','contact_basis','notes','question','basis','answer','business_line',
 'keywords','content','source','sku','value','conditions','currency','evidence','reason','review','status','stage','mode',
 'platform','official_status','application_status','scope','approval_evidence','trigger','action','category','type','text','purpose'}


def normalize(value):return unicodedata.normalize('NFKC',str(value)).casefold()
def searchable(record,sensitive=False):
    record=record if sensitive else public_record(record)
    if isinstance(record.get('tags'),list):record=dict(record,notes=str(record.get('notes',''))+' '+' '.join(t for t in record['tags'] if isinstance(t,str)))
    text='\n'.join(normalize(value) for key,value in record.items() if key in SEARCH_FIELDS and (sensitive or key!='contact') and isinstance(value,(str,int,float)))
    labels={'COMPLETED':'已完成','QUEUED':'排队等待','RUNNING':'正在导入','PREVIEW':'待确认预览','PAUSED':'权限变化已暂停',
            'CANCELLED':'已取消','BLOCKED':'已阻断','ACCEPTED':'平台已接受','REJECTED':'平台未接受','UNKNOWN':'结果未知','CALLING':'调用中'}
    return text+'\n'+labels.get(record.get('status'),'')
def matches(record,terms,sensitive=False):
    text=searchable(record,sensitive);return all(term in text for term in terms)


class QueryIndex:
    def __init__(self,store,db):
        self.store=store
        from .assignments import migrate
        migrate(db)
        from .leadops import migrate as migrate_leads
        migrate_leads(db)
        from .scoring import migrate as migrate_scoring
        migrate_scoring(db)
        db.executescript('''
        CREATE TABLE IF NOT EXISTS index_config(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS record_index(rowid INTEGER PRIMARY KEY,record_id TEXT UNIQUE,version INTEGER,
          secondary_account_id TEXT DEFAULT '',status_tag TEXT,grade_tag TEXT,due_at TEXT);
        CREATE INDEX IF NOT EXISTS ix_record_facets ON record_index(status_tag,grade_tag,record_id);
        CREATE VIRTUAL TABLE IF NOT EXISTS blind_search USING fts5(terms,content='',contentless_delete=1,detail=none);
        CREATE INDEX IF NOT EXISTS ix_records_order ON records(kind,updated_at DESC,id DESC);
        CREATE INDEX IF NOT EXISTS ix_records_account_order ON records(kind,account_id,updated_at DESC,id DESC);
        ''')
        row=db.execute("SELECT value FROM index_config WHERE key='blind_key'").fetchone()
        if not row:
            key=secrets.token_bytes(32)
            db.execute('INSERT INTO index_config VALUES (?,?)',('blind_key',protect(key.hex())))
        else:key=bytes.fromhex(unprotect(row[0]))
        if len(key)!=32:raise ValueError('本机检索密钥无效，请使用有效备份恢复')
        self.key=key
        for column in ('owner_id','owner_revision'):
            if column not in {r[1] for r in db.execute('PRAGMA table_info(record_index)')}:db.execute('ALTER TABLE record_index ADD COLUMN '+column+" TEXT DEFAULT ''")
        db.execute('CREATE INDEX IF NOT EXISTS ix_lead_owner ON record_index(owner_id,record_id)')
        if 'search_version' not in {r[1] for r in db.execute('PRAGMA table_info(record_index)')}:db.execute('ALTER TABLE record_index ADD COLUMN search_version INTEGER DEFAULT 0')
        # Readiness checks must not visit the wide encrypted-payload tables for every row.
        db.execute('CREATE INDEX IF NOT EXISTS ix_records_readiness ON records(kind,account_id,id,version)')
        db.execute('CREATE INDEX IF NOT EXISTS ix_index_readiness ON record_index(record_id,version,search_version)')
        version=db.execute("SELECT value FROM index_config WHERE key='search_format'").fetchone()
        if not version or version[0]!='privacy-v1':
            db.execute("INSERT INTO blind_search(blind_search) VALUES ('delete-all')")
            db.execute('UPDATE record_index SET search_version=0')
            db.execute("INSERT OR REPLACE INTO index_config VALUES ('search_format','privacy-v1')")
        if not db.execute("SELECT 1 FROM index_config WHERE key='conversation_format' AND value='assignment-v1'").fetchone():
            db.execute("UPDATE record_index SET search_version=0 WHERE record_id IN (SELECT id FROM records WHERE kind IN ('conversation','draft','activity','auto_eval'))")
            db.execute("INSERT OR REPLACE INTO index_config VALUES ('conversation_format','assignment-v1')")

    def tag(self,domain,value):return hashlib.blake2b((domain+'\0'+str(value)).encode(),key=self.key,digest_size=16).hexdigest()
    def tokens(self,record):
        text=searchable(record);grams={text[i:i+n] for n in (1,2,3) for i in range(max(0,len(text)-n+1))}
        domain='search:'+record.get('account_id','')
        return ' '.join('t'+self.tag(domain,g) for g in sorted(grams))
    def update(self,record,db):
        from .assignments import index_record
        index_record(self,record,db)
        entry=db.execute('SELECT rowid FROM record_index WHERE record_id=?',(record['id'],)).fetchone()
        values=(record['version'],record.get('secondary_account_id',''),self.tag('status',record.get('status','')),
                self.tag('grade',record.get('grade','')),record.get('due_at',''))
        if entry:
            rowid=entry[0];db.execute('DELETE FROM blind_search WHERE rowid=?',(rowid,))
            db.execute('UPDATE record_index SET version=?,secondary_account_id=?,status_tag=?,grade_tag=?,due_at=? WHERE rowid=?',values+(rowid,))
        else:
            rowid=db.execute('INSERT INTO record_index(record_id,version,secondary_account_id,status_tag,grade_tag,due_at) VALUES (?,?,?,?,?,?)',(record['id'],)+values).lastrowid
        db.execute('INSERT INTO blind_search(rowid,terms) VALUES (?,?)',(rowid,self.tokens(record)))
        db.execute('UPDATE record_index SET search_version=1 WHERE rowid=?',(rowid,))
        db.execute('UPDATE record_index SET owner_id=?,owner_revision=? WHERE rowid=?',
          ((record.get('owner_id','') if record['kind']=='lead' else ''),(record.get('owner_revision','') if record['kind']=='lead' else ''),rowid))
    def remove(self,db,record_id):
        from .assignments import remove_record
        remove_record(db,record_id)
        from .leadops import remove_record as remove_lead
        remove_lead(db,record_id)
        from .scoring import remove_record as remove_scoring
        remove_scoring(db,record_id)
        entry=db.execute('SELECT rowid FROM record_index WHERE record_id=?',(record_id,)).fetchone()
        if entry:db.execute('DELETE FROM blind_search WHERE rowid=?',(entry[0],));db.execute('DELETE FROM record_index WHERE rowid=?',(entry[0],))
    def rebuild(self,limit=500,account_id=None):
        with self.store.lock,self.store.connect() as db:
            clause=" AND (r.account_id=? OR (r.kind='account' AND r.id=?))" if account_id is not None else ''
            rows=db.execute('SELECT r.* FROM records r INDEXED BY ix_records_readiness WHERE NOT EXISTS (SELECT 1 FROM record_index ready INDEXED BY ix_index_readiness WHERE ready.record_id=r.id AND ready.version=r.version AND ready.search_version=1)'+clause+' LIMIT ?',([account_id,account_id] if account_id is not None else [])+[limit]).fetchall()
            started=time.perf_counter();processed=0
            for row in rows:
                self.update(self.store._decode(row),db);processed+=1
                if time.perf_counter()-started>.3:break
            orphans=db.execute('SELECT i.record_id FROM record_index i LEFT JOIN records r ON r.id=i.record_id WHERE r.id IS NULL LIMIT ?',(limit,)).fetchall()
            for row in orphans:self.remove(db,row[0])
        return processed

    def scope(self,kind,accounts,account_id='',alias='r'):
        column='id' if kind=='account' else 'account_id';parts=[alias+'.kind=?'];params=[kind]
        if accounts is not None:
            if not accounts:parts.append('0')
            else:
                parts.append(alias+'.'+column+' IN ('+','.join('?' for _ in accounts)+')');params.extend(accounts)
                if kind=='identity_link':
                    parts.append("(i.secondary_account_id='' OR i.secondary_account_id IN ("+','.join('?' for _ in accounts)+'))');params.extend(accounts)
        if account_id:parts.append(alias+'.'+column+'=?');params.append(account_id)
        return ' AND '.join(parts),params

    def signature(self,value):return hmac.new(self.key,value,hashlib.sha256).digest()
    def encode(self,payload):
        value=json.dumps(payload,separators=(',',':')).encode();return base64.urlsafe_b64encode(value+self.signature(value)).decode().rstrip('=')
    def decode(self,token):
        try:
            if len(token)>4096:raise ValueError()
            raw=base64.urlsafe_b64decode(token+'='*((-len(token))%4));value,signature=raw[:-32],raw[-32:]
            if not hmac.compare_digest(signature,self.signature(value)):raise ValueError()
            result=json.loads(value)
            if time.time()-result['issued']>1800 or result['issued']>time.time()+60:raise ValueError()
            return result
        except (ValueError,KeyError,TypeError):raise ValueError('翻页凭据失效，请刷新列表') from None


class RecordQuery:
    def __init__(self,core):self.core=core;self.store=core.store
    @property
    def index(self):return self.store.query
    def summary(self,user):
        from .store import now
        accounts=self.core.accounts(user);clause='';params=[]
        if accounts is not None:
            clause=' AND r.account_id IN ('+','.join('?' for _ in accounts)+')' if accounts else ' AND 0';params=list(accounts)
        pending=self.index.tag('status','待复核');confirmed=self.index.tag('status','已确认');excluded=self.index.tag('status','已排除')
        complete=self.index.tag('status','已完成');grade_a=self.index.tag('grade','A')
        with self.store.connect() as db:
            counts={r['kind']:r['n'] for r in db.execute('SELECT r.kind,count(*) n FROM records r WHERE 1'+clause+' GROUP BY r.kind',params)}
            platforms={r['account_id']:r['n'] for r in db.execute("SELECT r.account_id,count(*) n FROM records r WHERE r.kind='lead'"+clause+' GROUP BY r.account_id',params)}
            lead=db.execute("SELECT sum(i.status_tag=?),sum(i.status_tag=?),sum(i.grade_tag=? AND i.status_tag IN (?,?)),sum(i.grade_tag=? AND i.status_tag=?) FROM records r JOIN record_index i ON i.record_id=r.id AND i.version=r.version WHERE r.kind='lead'"+clause,[pending,confirmed,grade_a,confirmed,excluded,grade_a,confirmed]+params).fetchone()
            task=db.execute("SELECT sum(i.status_tag!=?),sum(i.status_tag!=? AND i.due_at!='' AND i.due_at<?) FROM records r JOIN record_index i ON i.record_id=r.id AND i.version=r.version WHERE r.kind='task'"+clause,[complete,complete,now()]+params).fetchone()
            pending_rows=db.execute("SELECT r.* FROM records r LEFT JOIN record_index i ON i.record_id=r.id WHERE r.kind IN ('lead','task') AND (i.record_id IS NULL OR i.version!=r.version)"+clause,params).fetchall()
        pending_count,confirmed_count,reviewed,a_confirmed=(int(v or 0) for v in lead);open_tasks,overdue=(int(v or 0) for v in task)
        for row in pending_rows:
            record=self.store._decode(row)
            if record['kind']=='lead':
                pending_count+=record.get('status')=='待复核';confirmed_count+=record.get('status')=='已确认'
                reviewed+=record.get('grade')=='A' and record.get('status') in ('已确认','已排除')
                a_confirmed+=record.get('grade')=='A' and record.get('status')=='已确认'
            else:
                open_tasks+=record.get('status')!='已完成';overdue+=record.get('status')!='已完成' and bool(record.get('due_at')) and record['due_at']<now()
        by_platform={'B站':0,'抖音':0};account_rows=self.core.list(user,'account')
        for account in account_rows:by_platform[account['platform']]=by_platform.get(account['platform'],0)+platforms.get(account['id'],0)
        currency={}
        for deal in self.store.iter_records('deal',accounts):
            code=deal.get('currency','未知');currency[code]=round(currency.get(code,0)+deal.get('amount',0),2)
        return {'accounts':len(account_rows),'sources':counts.get('source',0),'leads':counts.get('lead',0),'pending':pending_count,
          'confirmed':confirmed_count,'customers':counts.get('customer',0),'tasks_open':open_tasks,'overdue':overdue,
          'a_precision':round(a_confirmed/reviewed*100,1) if reviewed else None,'a_reviewed':reviewed,
          'deals':counts.get('deal',0),'revenue_by_currency':currency,'platforms':by_platform,'allowed_contacts':0,
          'delivery':'未连接：不可获知送达或已读','coverage':'仅覆盖人工录入与合法导入数据'}
    def _setup(self,user,kind,account_id,query):
        if self.core.systems.is_actor(user):raise PermissionError('系统任务不能使用交互查询或导出')
        from .service import SCHEMAS
        if kind not in SCHEMAS:raise ValueError('未知数据类型')
        self.core.access.read_kind(user,kind)
        if account_id:self.core.check_account(user,account_id)
        if not isinstance(query,str) or len(query)>120:raise ValueError('搜索内容最多120字')
        if query.strip() and user['role']=='审计只读':raise PermissionError('审计角色不能检索业务原文，请使用账号筛选')
        terms=normalize(query).split()
        if len(terms)>8:raise ValueError('一次最多搜索8个词')
        accounts=self.core.accounts(user)
        binding=self.index.tag('cursor',json.dumps([user['id'],user['role'],sorted(accounts) if accounts is not None else None,kind,account_id,terms,self.core.assignments.epoch(user)],ensure_ascii=False))
        return accounts,terms,binding

    def page(self,user,kind,account_id='',query='',cursor='',limit=30):
        if not isinstance(limit,int) or not 1<=limit<=100:raise ValueError('每页条数需为1至100')
        accounts,terms,binding=self._setup(user,kind,account_id,query)
        state=self.index.decode(cursor) if cursor else {'issued':time.time(),'binding':binding,'after':None,'anchor':None}
        if state.get('binding')!=binding:raise ValueError('权限或筛选条件已改变，请重新打开列表')
        if kind in ('delivery','import_job'):return self._special_page(user,kind,accounts,account_id,terms,state,limit)
        where,params=self.index.scope(kind,accounts,account_id)
        acl,acl_params=self.core.assignments.scope(user,kind);where+=acl;params+=acl_params
        join=(' JOIN record_index i ON i.record_id=r.id ' if terms else
              ' LEFT JOIN record_index i ON i.record_id=r.id ' if kind=='identity_link' else ' ')
        with self.store.connect() as db:
            if self.core.assignments.index_pending(user,kind,account_id,db):
                return {'items':[],'total':None,'has_more':False,'next_cursor':None,'index_pending':1,'relation_pending':True,'search_ready':False}
            if terms or (kind=='identity_link' and accounts is not None):
                # Check missing metadata without the dual-account filter, which requires that metadata.
                basic,basic_params=self.index.scope(kind,accounts if kind!='identity_link' else None,account_id)
                basic+=acl;basic_params+=acl_params
                if kind=='identity_link' and accounts is not None:
                    basic+=' AND r.account_id IN ('+','.join('?' for _ in accounts)+')' if accounts else ' AND 0';basic_params+=accounts
                pending=db.execute('SELECT count(*) FROM records r WHERE '+basic+' AND NOT EXISTS (SELECT 1 FROM record_index ready INDEXED BY ix_index_readiness WHERE ready.record_id=r.id AND ready.version=r.version AND ready.search_version=1)',basic_params).fetchone()[0]
                if pending:return {'items':[],'total':None,'has_more':False,'next_cursor':None,'index_pending':pending,'search_ready':False}
            anchor=state.get('anchor')
            if anchor is None:
                top=db.execute('SELECT r.updated_at,r.id FROM records r'+join+'WHERE '+where+' ORDER BY r.updated_at DESC,r.id DESC LIMIT 1',params).fetchone()
                anchor=list(top) if top else None;state['anchor']=anchor
            if anchor:where+=' AND (r.updated_at,r.id)<=(?,?)';params+=anchor
            total=None if terms else db.execute('SELECT count(*) FROM records r'+join+'WHERE '+where,params).fetchone()[0]
            if terms:
                probe_where=where;probe_params=list(params)
                if state.get('after'):probe_where+=' AND (r.updated_at,r.id)<(?,?)';probe_params+=state['after']
                probe=db.execute('SELECT r.* FROM records r'+join+'WHERE '+probe_where+' ORDER BY r.updated_at DESC,r.id DESC LIMIT 101',probe_params).fetchall()
                quick=[];last=None
                for candidate in probe[:100]:
                    record=self.store._decode(candidate);last=candidate
                    if matches(record,terms):quick.append(self.core.redact(user,record))
                    if len(quick)>=limit:
                        state['after']=[last['updated_at'],last['id']]
                        more=last['id']!=probe[-1]['id']
                        return {'items':quick,'total':None,'has_more':more,'next_cursor':self.index.encode(state) if more else None,
                                'index_pending':0,'search_ready':True,'scanned':probe.index(last)+1}
                candidate_accounts=[account_id] if account_id else (accounts if accounts is not None else [r[0] for r in db.execute("SELECT id FROM records WHERE kind='account'")])
                if kind=='account':candidate_accounts=['']
                grams=set()
                for term in terms:
                    size=min(3,len(term));grams.update(term[i:i+size] for i in range(len(term)-size+1))
                # Extra terms are checked against decrypted candidate records, so limiting
                # index clauses cannot cause false negatives or change query semantics.
                grams=sorted(grams)[:32]
                expression=' OR '.join('('+' AND '.join('t'+self.index.tag('search:'+a,g) for g in grams)+')' for a in candidate_accounts)
                if not expression:return {'items':[],'total':0,'has_more':False,'next_cursor':None,'search_ready':True,'index_pending':0}
                where+=' AND i.rowid IN (SELECT rowid FROM blind_search WHERE blind_search MATCH ?)'
                params.append(expression)
            if state.get('after'):where+=' AND (r.updated_at,r.id)<(?,?)';params+=state['after']
            if terms:
                # After a sparse probe, start with FTS candidates rather than scanning
                # the complete time-ordered record index to avoid a sort.
                raw=db.execute('SELECT r.* FROM record_index i CROSS JOIN records r WHERE i.record_id=r.id AND '+where+' ORDER BY r.updated_at DESC,r.id DESC LIMIT ?',params+[1001]).fetchall()
            else:raw=db.execute('SELECT r.* FROM records r'+join+'WHERE '+where+' ORDER BY r.updated_at DESC,r.id DESC LIMIT ?',params+[limit+1]).fetchall()
        result=[];consumed=0
        for row in raw[:1000 if terms else limit]:
            consumed+=1;record=self.store._decode(row)
            if not terms or matches(record,terms):result.append(self.core.redact(user,record))
            if len(result)>=limit:break
        more=consumed<len(raw)
        if consumed:state['after']=[raw[consumed-1]['updated_at'],raw[consumed-1]['id']]
        return {'items':result,'total':total,'has_more':more,'next_cursor':self.index.encode(state) if more else None,
                'index_pending':0,'search_ready':True,'scanned':consumed}

    def _special_page(self,user,kind,accounts,account_id,terms,state,limit):
        table='delivery_jobs' if kind=='delivery' else 'import_jobs';where=['1'];params=[]
        if accounts is not None:
            where.append('account_id IN ('+','.join('?' for _ in accounts)+')' if accounts else '0');params+=accounts
        if account_id:where.append('account_id=?');params.append(account_id)
        acl,acl_params=self.core.assignments.scope(user,kind,table)
        if acl:where.append(acl.removeprefix(' AND '));params+=acl_params
        with self.store.connect() as db:
            if self.core.assignments.index_pending(user,kind,account_id,db):
                return {'items':[],'total':None,'has_more':False,'next_cursor':None,'index_pending':1,'relation_pending':True,'search_ready':False}
            if not state.get('anchor'):
                top=db.execute('SELECT updated_at,id FROM '+table+' WHERE '+' AND '.join(where)+' ORDER BY updated_at DESC,id DESC LIMIT 1',params).fetchone();state['anchor']=list(top) if top else None
            if state['anchor']:where.append('(updated_at,id)<=(?,?)');params+=state['anchor']
            total=None if terms else db.execute('SELECT count(*) FROM '+table+' WHERE '+' AND '.join(where),params).fetchone()[0]
            if state.get('after'):where.append('(updated_at,id)<(?,?)');params+=state['after']
            rows=db.execute('SELECT * FROM '+table+' WHERE '+' AND '.join(where)+' ORDER BY updated_at DESC,id DESC LIMIT ?',params+[1001 if terms else limit+1]).fetchall()
        result=[];consumed=0
        for row in rows[:1000 if terms else limit]:
            consumed+=1
            record=self.core.delivery._decode(row) if kind=='delivery' else self.core.imports._public(row)
            if not terms or matches(record,terms):result.append(self.core.redact(user,record))
            if len(result)>=limit:break
        more=consumed<len(rows)
        if consumed:state['after']=[rows[consumed-1]['updated_at'],rows[consumed-1]['id']]
        return {'items':result,'total':total,'has_more':more,'next_cursor':self.index.encode(state) if more else None,'search_ready':True,'index_pending':0,'scanned':consumed}

    def iter_all(self,user,kind,account_id='',query='',snapshot=False,db=None,sensitive_query=False):
        accounts,terms,_=self._setup(user,kind,account_id,query)
        if kind in ('delivery','import_job'):
            table='delivery_jobs' if kind=='delivery' else 'import_jobs';where=['1'];params=[]
            if accounts is not None:where.append('account_id IN ('+','.join('?' for _ in accounts)+')' if accounts else '0');params+=accounts
            if account_id:where.append('account_id=?');params.append(account_id)
            acl,acl_params=self.core.assignments.scope(user,kind,table)
            if acl:where.append(acl.removeprefix(' AND '));params+=acl_params
            sql='SELECT * FROM '+table+' WHERE '+' AND '.join(where)+' ORDER BY updated_at DESC,id DESC'
        else:
            # Decode/filter secondary scope for legacy rows not yet indexed; never omit them.
            where,params=self.index.scope(kind,None if kind=='identity_link' else accounts,account_id)
            acl,acl_params=self.core.assignments.scope(user,kind);where+=acl;params+=acl_params
            sql='SELECT r.* FROM records r WHERE '+where+' ORDER BY r.updated_at DESC,r.id DESC'
        with ExitStack() as stack:
            db=db or stack.enter_context(self.store.connect())
            if self.core.assignments.index_pending(user,kind,account_id,db):raise ValueError('会话关联索引正在准备，请稍后重试；请由所有者检查本地索引任务是否启用')
            if snapshot:db.execute('BEGIN')
            cursor=db.execute(sql,params)
            while True:
                rows=cursor.fetchmany(200)
                if not rows:break
                for row in rows:
                    if kind=='delivery':record=self.core.delivery._decode(row)
                    elif kind=='import_job':record=self.core.imports._public(row)
                    else:record=self.store._decode(row)
                    if accounts is not None and (record.get('account_id',record['id']) not in accounts if kind!='account' else record['id'] not in accounts):continue
                    if record.get('secondary_account_id') and accounts is not None and record['secondary_account_id'] not in accounts:continue
                    if terms and not matches(record,terms,sensitive_query):continue
                    yield self.core.redact(user,record)
