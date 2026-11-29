import contextlib
from collections.abc import Mapping
import datetime as dt
import json
from pathlib import Path
import sqlite3
import threading
import uuid
from .security import protect, unprotect
SCHEMA_VERSION=15


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def uid():
    return uuid.uuid4().hex


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'workbench.sqlite3'
        self.lock = threading.RLock()
        with self.connect() as db:
            if db.execute('PRAGMA user_version').fetchone()[0]>SCHEMA_VERSION:
                raise ValueError('数据库由更高版本创建，不能用旧程序打开，请保留数据并使用对应版本')
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL,
              password TEXT NOT NULL,role TEXT NOT NULL,accounts TEXT NOT NULL,active INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS mfa_credentials(user_id TEXT PRIMARY KEY,epoch TEXT NOT NULL,
              secret TEXT NOT NULL,state TEXT NOT NULL,last_step INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS mfa_recovery(user_id TEXT,digest TEXT,used INTEGER NOT NULL,
              PRIMARY KEY(user_id,digest));
            CREATE TABLE IF NOT EXISTS mfa_limits(user_id TEXT PRIMARY KEY,failures INTEGER NOT NULL,
              window_start REAL NOT NULL,locked_until REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,kind TEXT NOT NULL,
              account_id TEXT NOT NULL DEFAULT '',payload TEXT NOT NULL,version INTEGER NOT NULL,
              created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS ix_kind_account ON records(kind,account_id,updated_at DESC);
            CREATE TABLE IF NOT EXISTS dedup(key TEXT PRIMARY KEY,record_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS backup_runs(id TEXT PRIMARY KEY,trigger TEXT,status TEXT,
              started_at TEXT,snapshot_at TEXT,finished_at TEXT,filename TEXT,bytes INTEGER,
              sha256 TEXT,code TEXT,plan_revision TEXT);
            CREATE INDEX IF NOT EXISTS ix_backup_runs_time ON backup_runs(started_at DESC,id DESC);
            CREATE TABLE IF NOT EXISTS secrets(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS douyin_inbox(application_id TEXT NOT NULL,receipt TEXT NOT NULL,
              body_digest TEXT NOT NULL,identity_digest TEXT NOT NULL,status TEXT NOT NULL,account_id TEXT NOT NULL,
              received_at TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(application_id,receipt));
            CREATE INDEX IF NOT EXISTS ix_douyin_inbox_identity ON douyin_inbox(application_id,identity_digest,received_at);
            CREATE INDEX IF NOT EXISTS ix_douyin_inbox_account ON douyin_inbox(account_id);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,time TEXT,
              actor TEXT,action TEXT,target TEXT,detail TEXT);
            CREATE TABLE IF NOT EXISTS member_permissions(user_id TEXT,permission TEXT,granted_by TEXT,PRIMARY KEY(user_id,permission));
            CREATE TABLE IF NOT EXISTS system_grants(account_id TEXT,task TEXT,enabled INTEGER,revision TEXT,PRIMARY KEY(account_id,task));
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,type TEXT,aggregate_id TEXT,
              status TEXT,created_at TEXT,payload TEXT);
            CREATE INDEX IF NOT EXISTS ix_events_queue ON events(status,created_at,id);
            CREATE TABLE IF NOT EXISTS event_meta(event_id TEXT PRIMARY KEY,revision TEXT,attempts INTEGER,
              code TEXT,basis TEXT,updated_at TEXT,token TEXT);
            CREATE TABLE IF NOT EXISTS event_runs(id TEXT PRIMARY KEY,event_id TEXT,account_id TEXT,
              attempt INTEGER,status TEXT,code TEXT,started_at TEXT,finished_at TEXT);
            CREATE INDEX IF NOT EXISTS ix_event_runs ON event_runs(event_id,attempt);
            CREATE TABLE IF NOT EXISTS event_retries(id TEXT PRIMARY KEY,event_id TEXT,account_id TEXT,
              requested_by TEXT,reason TEXT,created_at TEXT);
            CREATE INDEX IF NOT EXISTS ix_event_retries ON event_retries(event_id,created_at);
            CREATE TABLE IF NOT EXISTS record_versions(id TEXT,kind TEXT,account_id TEXT,payload TEXT,
              version INTEGER,created_at TEXT,updated_at TEXT,PRIMARY KEY(id,version));
            CREATE TABLE IF NOT EXISTS knowledge_chunks(id TEXT PRIMARY KEY,doc_id TEXT,account_id TEXT,
              doc_version INTEGER,payload TEXT);
            CREATE INDEX IF NOT EXISTS ix_chunks_scope ON knowledge_chunks(account_id,doc_id,doc_version);
            CREATE TABLE IF NOT EXISTS delivery_jobs(id TEXT PRIMARY KEY,draft_id TEXT,account_id TEXT,
              idempotency_key TEXT UNIQUE,status TEXT,payload TEXT,created_at TEXT,updated_at TEXT);
            CREATE TABLE IF NOT EXISTS quota_usage(bucket TEXT,job_id TEXT,units INTEGER,status TEXT,
              PRIMARY KEY(bucket,job_id));
            CREATE TABLE IF NOT EXISTS import_jobs(id TEXT PRIMARY KEY,account_id TEXT,owner_id TEXT,
              status TEXT,version INTEGER,cursor INTEGER,total INTEGER,summary TEXT,file TEXT,
              options TEXT,lease TEXT,lease_until TEXT,created_at TEXT,updated_at TEXT);
            CREATE INDEX IF NOT EXISTS ix_import_queue ON import_jobs(status,lease_until,created_at);
            CREATE TABLE IF NOT EXISTS import_payloads(job_id TEXT PRIMARY KEY,file TEXT,options TEXT);
            INSERT OR IGNORE INTO import_payloads SELECT id,file,options FROM import_jobs WHERE file!='';
            UPDATE import_jobs SET file='',options='' WHERE file!='';
            ''')
            if 'account_id' not in {r[1] for r in db.execute('PRAGMA table_info(audit)')}:db.execute("ALTER TABLE audit ADD COLUMN account_id TEXT DEFAULT ''")
            columns={r[1] for r in db.execute('PRAGMA table_info(audit)')}
            if 'actor_id' not in columns:db.execute("ALTER TABLE audit ADD COLUMN actor_id TEXT DEFAULT ''")
            if 'actor_type' not in columns:db.execute("ALTER TABLE audit ADD COLUMN actor_type TEXT DEFAULT 'legacy'")
            db.execute('CREATE INDEX IF NOT EXISTS ix_audit_account ON audit(account_id,id DESC)')
            from .query import QueryIndex
            self.query=QueryIndex(self,db)
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        self.set_default('business', {'name':'我的业务','keywords':[], 'exclude_words':[], 'service_area':'', 'description':''})
        self.set_default('model', {'url':'','name':'','enabled':False,'daily_limit':100})
        self.set_default('policy', {'paused':True,'raw_retention_days':30,'audit_retention_days':180})
        self.set_default('embedding', {'url':'','name':'','enabled':False,'daily_limit':100,'min_similarity':0.65,'revision':uid()})
        self.set_default('reranker', {'url':'','name':'','enabled':False,'daily_limit':100,'revision':uid()})

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def set_default(self, key, value):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',(key,json.dumps(value,ensure_ascii=False)))

    def setting(self, key, value=None):
        with self.connect() as db:
            if value is not None:
                db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,json.dumps(value,ensure_ascii=False)))
            row = db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
            return json.loads(row[0]) if row else {}

    def secret(self, key, value=None, db=None):
        if db is None:
            with self.connect() as connection:
                return self.secret(key, value, db=connection)
        if value is not None:
            if value:
                db.execute('INSERT OR REPLACE INTO secrets VALUES (?,?)', (key, protect(value)))
            else:
                db.execute('DELETE FROM secrets WHERE key=?', (key,))
            return None
        row = db.execute('SELECT value FROM secrets WHERE key=?', (key,)).fetchone()
        return unprotect(row[0]) if row else ''

    def _decode(self, row):
        if not row:
            raise ValueError('记录不存在或已删除')
        return dict(json.loads(unprotect(row['payload'])),id=row['id'],kind=row['kind'],account_id=row['account_id'],
                    version=row['version'],created_at=row['created_at'],updated_at=row['updated_at'])

    def get(self, record_id, db=None):
        if db:
            return self._decode(db.execute('SELECT * FROM records WHERE id=?',(record_id,)).fetchone())
        with self.connect() as db:
            return self.get(record_id,db)

    def list(self, kind, accounts=None, limit=None):
        return list(self.iter_records(kind,accounts,limit))

    def iter_records(self,kind,accounts=None,limit=None):
        with self.connect() as db:
            if accounts is not None and not accounts:return
            clause=' AND account_id IN ('+','.join('?' for _ in accounts)+')' if accounts is not None else ''
            sql='SELECT * FROM records WHERE kind=?'+clause+' ORDER BY updated_at DESC,id DESC'+(' LIMIT ?' if limit is not None else '')
            params=[kind]+(list(accounts) if accounts is not None else [])+([limit] if limit is not None else [])
            cursor=db.execute(sql,params)
            while True:
                rows=cursor.fetchmany(200)
                if not rows:break
                for row in rows:yield self._decode(row)

    def reload_query(self):
        from .query import QueryIndex
        with self.connect() as db:self.query=QueryIndex(self,db)

    def put(self, kind, data, account_id='', record_id=None, version=None, db=None):
        if db is None:
            with self.lock, self.connect() as db:
                return self.put(kind,data,account_id,record_id,version,db)
        current = self.get(record_id,db) if record_id else None
        if current and current['kind'] != kind:
            raise ValueError('记录类型不匹配')
        if current and (version is None or int(version) != current['version']):
            raise ValueError('记录已被修改，请刷新后重试')
        if account_id:
            account=db.execute('SELECT kind FROM records WHERE id=?',(account_id,)).fetchone()
            if not account or account['kind']!='account':raise ValueError('经营账号不存在，不能写入关联记录')
        links={
            'lead':{'source_id':'source','customer_id':'customer'},
            'customer':{'source_lead_id':'lead'},'draft':{'conversation_id':'conversation'},
            'task':{'customer_id':'customer','lead_id':'lead'},'deal':{'customer_id':'customer'},
            'activity':{'conversation_id':'conversation','draft_id':'draft'},
            'identity_link':{'left_customer_id':'customer','right_customer_id':'customer'}
        }.get(kind,{})
        for field,expected in links.items():
            if not data.get(field):continue
            target=db.execute('SELECT kind,account_id FROM records WHERE id=?',(data[field],)).fetchone()
            if not target or target['kind']!=expected:raise ValueError('关联记录已删除或类型无效，请刷新重试')
            if kind!='identity_link' and target['account_id']!=account_id:raise ValueError('关联记录必须属于同一经营账号')
        record_id = record_id or uid()
        if current and kind in ('knowledge','fact','faq'):
            db.execute('INSERT OR IGNORE INTO record_versions SELECT * FROM records WHERE id=?',(record_id,))
        payload = {k:v for k,v in data.items() if k not in ('id','kind','account_id','version','created_at','updated_at')}
        db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?,?)',
                   (record_id,kind,account_id,protect(json.dumps(payload,ensure_ascii=False)),
                    current['version']+1 if current else 1,current['created_at'] if current else now(),now()))
        if kind in ('knowledge','fact','faq'):
            db.execute('INSERT OR IGNORE INTO record_versions SELECT * FROM records WHERE id=?',(record_id,))
        saved=self.get(record_id,db)
        self.query.update(saved,db)
        return saved

    def log(self, actor, action, target='', detail='',db=None,account_id=None):
        if db is None:
            with self.connect() as transaction:return self.log(actor,action,target,detail,transaction,account_id)
        if account_id is None:
            row=db.execute('SELECT kind,account_id FROM records WHERE id=?',(target,)).fetchone() if target else None
            account_id=(target if row['kind']=='account' else row['account_id']) if row else ''
            if target and row is None:
                job=db.execute('SELECT account_id FROM delivery_jobs WHERE id=?',(target,)).fetchone()
                if job:account_id=job['account_id']
        from .privacy import mask_text
        member=isinstance(actor,Mapping)
        actor_type=('system_task' if actor.get('role')=='系统任务' else 'member') if member else 'service'
        if member and getattr(actor,'delegate_id',''):detail=str(detail)+'; delegated_by='+actor.delegate_id+'; task_root='+actor.root_id
        db.execute('INSERT INTO audit(time,actor,action,target,detail,account_id,actor_id,actor_type) VALUES (?,?,?,?,?,?,?,?)',
                   (now(),actor['name'] if member else actor,action,target,mask_text(str(detail))[:1000],account_id,actor.get('id','') if member else '',actor_type))

    def event(self, event_type, record_id, payload=None, db=None):
        if db is None:
            with self.connect() as db:
                return self.event(event_type,record_id,payload,db)
        db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',
                   (uid(),event_type,record_id,'PENDING',now(),protect(json.dumps(payload or {}))))

    def delete_events(self,db,record_id):
        for table in ('event_meta','event_runs','event_retries'):
            db.execute('DELETE FROM '+table+' WHERE event_id IN (SELECT id FROM events WHERE aggregate_id=?)',(record_id,))
        db.execute('DELETE FROM events WHERE aggregate_id=?',(record_id,))

    def backup(self,progress=None):
        folder = self.directory / 'backups'
        folder.mkdir(exist_ok=True)
        if folder.resolve().parent!=self.directory.resolve() or folder.is_symlink():raise ValueError('备份目录路径无效')
        name = 'backup_' + dt.datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uid()[:6] + '.sqlite3'
        target = folder / name
        pending=folder/('.pending_'+name)
        root=folder.resolve()
        if target.resolve().parent!=root or pending.resolve().parent!=root:raise ValueError('备份文件路径无效')
        with self.lock, self.connect() as db:
            if target.exists():raise FileExistsError('备份名称已存在，请重试')
            with pending.open('xb'):pass
            out=None
            try:
                out=sqlite3.connect(pending);db.backup(out,pages=256,progress=progress);out.close();out=None
                # Windows rename refuses an existing target. Publish only a closed,
                # completed SQLite copy; interrupted pending files are not listed.
                pending.rename(target)
            except BaseException:
                if out is not None:out.close()
                pending.unlink(missing_ok=True);raise
        return name
