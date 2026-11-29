"""Checkpointed CSV ingestion with account-scoped previews and resumable jobs."""
import csv
import datetime as dt
import hashlib
import io
import json
import threading
from .security import protect,unprotect
from .store import now,uid


def purge_jobs(db,ids=(),cancel_accounts=None,contains=None):
    """Drop staged raw copies so an old import cannot recreate deleted business evidence."""
    contains=contains or set(ids).__contains__
    last=''
    while True:
        batch=db.execute('SELECT * FROM import_jobs WHERE id>? ORDER BY id LIMIT 100',(last,)).fetchall()
        if not batch:break
        for raw in batch:_purge_job(db,raw,contains,cancel_accounts)
        last=batch[-1]['id']


def _purge_job(db,raw,contains,cancel_accounts):
    summary=json.loads(unprotect(raw['summary']))
    intersects=cancel_accounts is not None and any(contains(s) for s in summary.get('source_ids',[]))
    cancel=raw['status'] in ('PREVIEW','QUEUED','RUNNING','PAUSED') and (cancel_accounts is None or raw['account_id'] in cancel_accounts)
    if intersects or cancel or cancel_accounts is None:
        summary['preview']=[];summary['source_ids']=[s for s in summary.get('source_ids',[]) if not contains(s)]
        if cancel:summary['reason']='隐私删除、恢复或留存清理已取消暂存文件，请使用当前有效资料重新导入'
        db.execute("UPDATE import_jobs SET summary=?,file='',options='',status=?,lease='',lease_until='',version=version+1 WHERE id=?",
            (protect(json.dumps(summary,ensure_ascii=False)),'CANCELLED' if cancel else raw['status'],raw['id']))
        db.execute('DELETE FROM import_payloads WHERE job_id=?',(raw['id'],))


def parse_csv(text):
    if not isinstance(text,str) or not text or len(text.encode('utf8'))>10*1024*1024:raise ValueError('CSV需为1字节至10MB的UTF-8文本')
    try:
        reader=csv.DictReader(io.StringIO(text.lstrip('\ufeff')),strict=True)
        columns=reader.fieldnames or []
        if not columns or any(not c.strip() for c in columns) or len(set(columns))!=len(columns):
            raise ValueError('CSV列名不能为空或重复')
        if len(columns)>100:raise ValueError('CSV最多支持100列')
        rows=[]
        for row in reader:
            rows.append(row)
            if len(rows)>10000:raise ValueError('每批最多10000行')
        if not rows:raise ValueError('CSV没有数据行')
        return columns,rows
    except csv.Error:raise ValueError('CSV结构有误，请检查引号、分隔符及字段长度') from None


class ImportEngine:
    def __init__(self,core):self.core=core;self.store=core.store;self.cache={};self.cache_lock=threading.Lock()
    def columns(self,user,text,account_id):
        self.core.writable(user,'source');self.core.check_account(user,account_id)
        columns,rows=parse_csv(text)
        return {'columns':columns,'rows':len(rows),'examples':[{k:str(v or '')[:120] for k,v in r.items() if k is not None} for r in rows[:3]]}
    def _row(self,raw,options):
        from .service import SCHEMAS,valid_time
        if None in raw:raise ValueError('列数多于表头')
        row={key:str(raw.get(column) or '').strip() for key,column in options['mapping'].items() if column}
        row.update(account_id=options['account_id'],collection_basis=row.get('collection_basis') or options['basis'],
                   source_type=row.get('source_type') or options['source_type'])
        if not row.get('content_text'):raise ValueError('原文内容为空')
        for key,value in row.items():
            if len(str(value))>30000:raise ValueError('字段内容超过30000字')
        row['occurred_at']=valid_time(row.get('occurred_at',''),'原文发生时间')
        if row['source_type'] not in SCHEMAS['source']['fields']['source_type'][3]:raise ValueError('来源类型不在允许范围内')
        return row

    def preview(self,user,data):
        self.core.writable(user,'source');account_id=data.get('account_id');self.core.check_account(user,account_id)
        text=data.get('text','');columns,rows=parse_csv(text)
        from .service import SCHEMAS
        mapping=data.get('mapping') or {k:k for k in SCHEMAS['source']['fields'] if k in columns and k!='account_id'}
        if not isinstance(mapping,dict) or any(k not in SCHEMAS['source']['fields'] or k=='account_id' or v not in columns for k,v in mapping.items() if v):
            raise ValueError('字段映射无效，不能通过CSV更换经营账号')
        if not mapping.get('content_text'):raise ValueError('必须映射原文内容列')
        basis=str(data.get('basis','')).strip()
        if not basis or len(basis)>30000:raise ValueError('请填写合法来源与处理依据（最多30000字）')
        source_type=data.get('source_type','官方导出')
        if source_type not in SCHEMAS['source']['fields']['source_type'][3]:raise ValueError('请选择有效来源类型')
        options={'mapping':mapping,'basis':basis,'source_type':source_type,'account_id':account_id}
        fingerprint=hashlib.sha256((user['id']+text+json.dumps(options,ensure_ascii=False,sort_keys=True)).encode()).hexdigest()
        key='import-job:'+fingerprint
        with self.store.lock,self.store.connect() as db:
            hit=db.execute('SELECT record_id FROM dedup WHERE key=?',(key,)).fetchone()
            if hit:
                row=db.execute('SELECT * FROM import_jobs WHERE id=?',(hit[0],)).fetchone()
                if row:return self._public(row,preview=True)
            errors=[];preview=[];valid=0
            for i,raw in enumerate(rows):
                try:
                    row=self._row(raw,options);valid+=1
                    if i<20:preview.append({'line':i+2,'content':row['content_text'][:120],'errors':[]})
                except ValueError as exc:
                    item={'line':i+2,'errors':[str(exc)]};errors.append(item)
                    if i<20:preview.append(dict(item,content=''))
            summary={'valid':valid,'accepted':0,'created':0,'duplicates':0,'errors':errors,'source_ids':[],
                     'preview':preview,'file_sha256':hashlib.sha256(text.encode()).hexdigest(),'reason':''}
            job_id=uid();stamp=now()
            db.execute('INSERT INTO import_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (job_id,account_id,user['id'],'PREVIEW',1,0,len(rows),protect(json.dumps(summary,ensure_ascii=False)),
                 '','','','',stamp,stamp))
            db.execute('INSERT INTO import_payloads VALUES (?,?,?)',(job_id,protect(text),protect(json.dumps(options,ensure_ascii=False))))
            db.execute('INSERT INTO dedup VALUES (?,?)',(key,job_id))
        self.store.log(user,'import.previewed',job_id,f'{valid}/{len(rows)}')
        return self.get(user,job_id,preview=True)

    def _public(self,row,preview=False):
        summary=json.loads(unprotect(row['summary']))
        result={'id':row['id'],'kind':'import_job','name':'CSV后台导入','account_id':row['account_id'],
               'status':row['status'],'version':row['version'],'progress':row['cursor'],'total':row['total'],
               'valid':summary['valid'],'accepted':summary['accepted'],'created':summary['created'],'duplicates':summary['duplicates'],
               'errors_count':len(summary['errors']),'errors':summary['errors'][:100],'reason':summary.get('reason',''),
               'created_at':row['created_at'],'updated_at':row['updated_at']}
        if preview:result['preview']=summary['preview']
        return result
    def _get(self,job_id,db):
        row=db.execute('SELECT * FROM import_jobs WHERE id=?',(job_id,)).fetchone()
        if not row:raise ValueError('导入任务不存在')
        return row
    def get(self,user,job_id,preview=False):
        self.core.access.read_kind(user,'import_job')
        with self.store.connect() as db:row=self._get(job_id,db)
        self.core.check_account(user,row['account_id'])
        if preview:self.core.writable(user,'source')
        return self._public(row,preview)
    def list(self,user):
        self.core.access.read_kind(user,'import_job')
        allowed=self.core.accounts(user)
        if allowed==[]:return []
        where='' if allowed is None else ' WHERE account_id IN ('+','.join('?' for _ in allowed)+')'
        with self.store.connect() as db:rows=db.execute('SELECT * FROM import_jobs'+where+' ORDER BY created_at DESC LIMIT 1000',allowed or []).fetchall()
        return [self._public(row) for row in rows]
    def commit(self,user,job_id,version):
        self.core.writable(user,'source');self.get(user,job_id)
        with self.store.lock,self.store.connect() as db:
            row=self._get(job_id,db)
            if row['status'] in ('QUEUED','RUNNING','COMPLETED'):return self._public(row)
            if row['status']!='PREVIEW' or not isinstance(version,int) or isinstance(version,bool) or row['version']!=version:raise ValueError('预览版本缺失或状态已改变，请重新查看任务')
            db.execute("UPDATE import_jobs SET status='QUEUED',owner_id=?,version=version+1,updated_at=? WHERE id=?",(user['id'],now(),job_id))
        self.store.log(user,'import.queued',job_id)
        return self.get(user,job_id)
    def control(self,user,job_id,action):
        self.core.writable(user,'source');self.get(user,job_id)
        with self.store.lock,self.store.connect() as db:
            row=self._get(job_id,db)
            if action=='cancel':
                if row['status']=='COMPLETED':raise ValueError('已完成任务不能取消；如需删除记录请走数据清理流程')
                summary=json.loads(unprotect(row['summary']));summary['preview']=[]
                db.execute("UPDATE import_jobs SET status='CANCELLED',file='',options='',summary=?,lease='',lease_until='',version=version+1,updated_at=? WHERE id=?",(protect(json.dumps(summary,ensure_ascii=False)),now(),job_id))
                db.execute('DELETE FROM import_payloads WHERE job_id=?',(job_id,))
            elif action=='resume':
                if row['status']!='PAUSED' or not db.execute('SELECT 1 FROM import_payloads WHERE job_id=?',(job_id,)).fetchone():raise ValueError('只有保留原文件的暂停任务可以继续')
                db.execute("UPDATE import_jobs SET status='QUEUED',owner_id=?,lease='',lease_until='',version=version+1,updated_at=? WHERE id=?",(user['id'],now(),job_id))
            else:raise ValueError('未知任务操作')
        self.store.log(user,'import.'+action,job_id)
        with self.cache_lock:self.cache.pop(job_id,None)
        return self.get(user,job_id)
    def errors_csv(self,user,job_id):
        self.get(user,job_id)
        with self.store.connect() as db:summary=json.loads(unprotect(self._get(job_id,db)['summary']))
        out=io.StringIO();writer=csv.writer(out);writer.writerow(['行号','错误原因'])
        for error in summary['errors']:writer.writerow([error['line'],'；'.join(error['errors'])])
        return '\ufeff'+out.getvalue()
    def recover(self):
        with self.store.connect() as db:
            db.execute("UPDATE import_jobs SET status='QUEUED',lease='',lease_until='' WHERE status='RUNNING'")
    def expire(self):
        cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=7)).isoformat(timespec='seconds')
        with self.store.lock,self.store.connect() as db:
            for row in db.execute("SELECT * FROM import_jobs WHERE status IN ('PREVIEW','PAUSED') AND updated_at<?",(cutoff,)).fetchall():
                summary=json.loads(unprotect(row['summary']));summary.update(preview=[],reason='暂存文件超过7天，已清理，请重新导入')
                db.execute("UPDATE import_jobs SET status='CANCELLED',file='',options='',summary=?,version=version+1 WHERE id=?",(protect(json.dumps(summary,ensure_ascii=False)),row['id']))
                db.execute('DELETE FROM import_payloads WHERE job_id=?',(row['id'],))
                with self.cache_lock:self.cache.pop(row['id'],None)
    def process(self,limit=100):
        # Keep WAL open for the batch without a read transaction. Closing the last
        # connection after each small operation otherwise forces repeated checkpoints.
        with self.store.connect() as anchor:
            anchor.execute('SELECT 1 FROM records LIMIT 1').fetchone()
            return self._process(limit)
    def _process(self,limit=100):
        lease=uid();expiry=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(seconds=60)).isoformat(timespec='seconds')
        with self.store.lock,self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM import_jobs WHERE status='QUEUED' OR (status='RUNNING' AND lease_until<?) ORDER BY created_at LIMIT 1",(now(),)).fetchone()
            if not row:return None
            job_id=row['id'];db.execute("UPDATE import_jobs SET status='RUNNING',lease=?,lease_until=? WHERE id=?",(lease,expiry,job_id))
        with self.store.connect() as db:payload=db.execute('SELECT file,options FROM import_payloads WHERE job_id=?',(job_id,)).fetchone()
        if not payload:return job_id
        options=json.loads(unprotect(payload['options']));summary=json.loads(unprotect(row['summary']))
        with self.cache_lock:
            if job_id not in self.cache:self.cache[job_id]=parse_csv(unprotect(payload['file']))[1]
            rows=self.cache[job_id]
        cursor=row['cursor'];pre_errors={r['line'] for r in summary['errors']}
        for index in range(cursor,min(len(rows),cursor+max(1,limit))):
            with self.store.lock,self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current=db.execute('SELECT status,lease,owner_id,account_id FROM import_jobs WHERE id=?',(job_id,)).fetchone()
                if current is None:break
                if current['status']!='RUNNING' or current['lease']!=lease:break
                savepoint=False
                try:
                    with self.core.systems.using(db):actor=self.core.systems.issue('source.import',current['account_id'],job_id,current['owner_id'])
                    db.execute('SAVEPOINT import_row')
                    savepoint=True
                    if index+2 not in pre_errors:
                        source=self.core.save(actor,'source',self._row(rows[index],options),provenance={'job_id':job_id,'row':index+2},db=db)
                        summary['accepted']+=1;summary['source_ids'].append(source['id'])
                        fresh=source.get('_import_job_id')==job_id and source.get('_import_row')==index+2
                        summary['created' if fresh else 'duplicates']+=1
                    db.execute('RELEASE import_row')
                    savepoint=False
                except PermissionError:
                    if savepoint:db.execute('ROLLBACK TO import_row');db.execute('RELEASE import_row')
                    summary['reason']='系统导入权限或处理人的账号/来源写入权限已失效'
                    db.execute("UPDATE import_jobs SET status='PAUSED',cursor=?,summary=?,lease='',lease_until='',updated_at=? WHERE id=?",(cursor,protect(json.dumps(summary,ensure_ascii=False)),now(),job_id))
                    break
                except ValueError as exc:
                    if savepoint:db.execute('ROLLBACK TO import_row');db.execute('RELEASE import_row')
                    if index+2 not in pre_errors:summary['errors'].append({'line':index+2,'errors':[str(exc)]})
                cursor=index+1
                db.execute('UPDATE import_jobs SET cursor=?,summary=?,version=version+1,updated_at=? WHERE id=? AND lease=? AND status=\'RUNNING\'',
                           (cursor,protect(json.dumps(summary,ensure_ascii=False)),now(),job_id,lease))
        with self.store.lock,self.store.connect() as db:
            current=self._get(job_id,db)
            if current['status']=='RUNNING' and current['lease']==lease:
                complete=cursor>=len(rows)
                if complete:
                    db.execute('DELETE FROM import_payloads WHERE job_id=?',(job_id,))
                    batch=self.store.put('import_batch',{'name':'后台CSV导入','total':len(rows),'accepted':summary['accepted'],
                         'new_records':summary['created'],'duplicates':summary['duplicates'],'errors':summary['errors'],
                         'source_ids':list(dict.fromkeys(summary['source_ids'])),'job_id':job_id},current['account_id'],db=db)
                    summary['batch_id']=batch['id']
                    summary['preview']=[]
                db.execute("UPDATE import_jobs SET status=?,file=?,options=?,summary=?,lease='',lease_until='',updated_at=? WHERE id=?",
                           ('COMPLETED' if complete else 'QUEUED','' if complete else current['file'],'' if complete else current['options'],protect(json.dumps(summary,ensure_ascii=False)),now(),job_id))
            else:complete=current['status'] in ('CANCELLED','COMPLETED','PAUSED')
        if complete:
            with self.cache_lock:self.cache.pop(job_id,None)
        return job_id
