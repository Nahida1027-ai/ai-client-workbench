"""Bounded-memory restore validation and deletion replay in an isolated SQLite stage."""
import json
from .security import unprotect
from .store import now,uid

REFS=('account_id','source_id','source_lead_id','customer_id','conversation_id','lead_id',
      'left_customer_id','right_customer_id','secondary_account_id','faq_id','auto_eval_id','draft_id')


class RestoreStage:
    def __init__(self,core,store,db,progress):
        self.core=core;self.store=store;self.db=db;self.progress=progress
    def records(self,kind=None):
        last=''
        while True:
            where='id>?'+(' AND kind=?' if kind else '')
            # Stable IDs, not rowids: Store.put uses REPLACE and changes rowid.
            rows=self.db.execute('SELECT * FROM records WHERE '+where+' ORDER BY id LIMIT 100',[last]+([kind] if kind else [])).fetchall()
            if not rows:return
            for row in rows:yield self.store._decode(row)
            last=rows[-1]['id']
    def validate(self,ledger):
        db=self.db;db.execute('PRAGMA temp_store=FILE')
        db.execute('CREATE TEMP TABLE restore_refs(parent TEXT,child TEXT,PRIMARY KEY(parent,child)) WITHOUT ROWID')
        db.execute('CREATE TEMP TABLE restore_deleted(id TEXT PRIMARY KEY) WITHOUT ROWID')
        for entry in ledger:db.executemany('INSERT OR IGNORE INTO restore_deleted VALUES (?)',((rid,) for rid in entry['ids']))
        total=db.execute('SELECT count(*) FROM records').fetchone()[0];done=0
        for record in self.records():
            refs=[record.get(key) for key in REFS]
            for reference in record.get('knowledge_refs',[]):refs.append(reference.get('id'))
            if any(value is not None and not isinstance(value,str) for value in refs):raise ValueError('备份记录的关联标识无效')
            db.executemany('INSERT OR IGNORE INTO restore_refs VALUES (?,?)',((value,record['id']) for value in refs if value))
            done+=1
            if done%250==0:self.progress('validate',done,total)
        self.progress('validate',done,total)
        fields={'record_versions':('payload',),'knowledge_chunks':('payload',),'delivery_jobs':('payload',),'events':('payload',),
          'secrets':('value',),'import_jobs':('summary','file','options'),'import_payloads':('file','options'),
          'event_meta':('basis',),'event_retries':('reason',),'mfa_credentials':('secret',),'assignment_history':('reason',),
          'score_profiles':('draft',),'score_revisions':('payload',),'score_evaluations':('payload',)}
        for table,columns in fields.items():
            done=0;total=db.execute('SELECT count(*) FROM '+table).fetchone()[0]
            for row in db.execute('SELECT '+','.join(columns)+' FROM '+table):
                for value in row:
                    if value:
                        text=unprotect(value)
                        if columns==('payload',) or table in ('event_meta','score_profiles'):json.loads(text)
                done+=1
                if done%250==0:self.progress('validate_aux',done,total)
            self.progress('validate_aux',done,total)
        self.core.scoring.validate_restore(db)
    def sanitize(self,user,name,rollback):
        db=self.db
        self.progress('deletions',0,0)
        db.execute('''WITH RECURSIVE closure(id) AS (
          SELECT id FROM restore_deleted UNION
          SELECT refs.child FROM restore_refs refs JOIN closure c ON refs.parent=c.id)
          INSERT OR IGNORE INTO restore_deleted SELECT id FROM closure''')
        removed=db.execute('SELECT count(*) FROM records WHERE id IN (SELECT id FROM restore_deleted)').fetchone()[0]
        last=''
        while True:
            ids=[r[0] for r in db.execute('SELECT id FROM restore_deleted WHERE id>? ORDER BY id LIMIT 100',(last,))]
            if not ids:break
            for rid in ids:
                self.store.query.remove(db,rid)
                db.execute('DELETE FROM records WHERE id=?',(rid,));db.execute('DELETE FROM record_versions WHERE id=?',(rid,))
                db.execute('DELETE FROM knowledge_chunks WHERE doc_id=?',(rid,));db.execute('DELETE FROM dedup WHERE record_id=?',(rid,))
                self.store.delete_events(db,rid)
            last=ids[-1];self.progress('deletions',0,0)
        safety=self.preserve_safety()
        # "present" is the trusted rollback snapshot created under the maintenance lock.
        # SQL copying bounds Python memory even for long audit and assignment histories.
        for table in ('users','member_permissions','system_grants','mfa_credentials','mfa_recovery','mfa_limits'):
            db.execute('DELETE FROM '+table);db.execute('INSERT INTO '+table+' SELECT * FROM present.'+table)
        for row in db.execute('SELECT user_id FROM mfa_credentials').fetchall():db.execute('UPDATE mfa_credentials SET epoch=? WHERE user_id=?',(uid(),row[0]))
        db.execute('DELETE FROM secrets');db.execute('DELETE FROM audit')
        db.execute('INSERT INTO audit SELECT * FROM present.audit')
        db.execute('DELETE FROM douyin_inbox')
        db.execute('''INSERT INTO douyin_inbox SELECT i.* FROM present.douyin_inbox i
            WHERE i.account_id='' OR EXISTS (SELECT 1 FROM records a WHERE a.id=i.account_id AND a.kind='account')''')
        db.execute("UPDATE events SET status='CANCELLED' WHERE status IN ('PENDING','PROCESSING','PAUSED','FAILED')")
        db.execute("UPDATE event_meta SET revision=lower(hex(randomblob(16))),code=CASE WHEN event_id IN (SELECT id FROM events WHERE status='CANCELLED') THEN 'RESTORED' ELSE code END,token='',updated_at=?",(now(),))
        db.execute("UPDATE event_runs SET status='CANCELLED',code='RESTORED',finished_at=? WHERE status='PROCESSING'",(now(),))
        total=db.execute('SELECT count(*) FROM records').fetchone()[0];done=0
        for record in self.records():
            kind=record['kind'];changed=False
            if kind=='account':record.update(status='恢复后未授权',grant_version=record.get('grant_version',0)+1,scope='',expires_at='');changed=True
            elif kind=='permission':record.update(status='恢复后已失效',verified=False);changed=True
            elif kind=='conversation':record.update(mode='人工接管',control_version=record.get('control_version',0)+1);changed=True
            elif kind=='draft':record.update(status='恢复后待重新审核');changed=True
            elif kind=='lead':record,changed=self.core.leadops.restored_owner_from_db(db,record)
            if changed:self.store.put(kind,record,record['account_id'],record['id'],record['version'],db)
            done+=1
            if done%250==0:self.progress('sanitize',done,total)
        self.core.assignments.restore_from_db(self.store,db,self.records('conversation'))
        self.core.leadops.restore_commands_from_db(db)
        self.core.backup_plan.restore_current(db)
        self.core.scoring.restore_current(db)
        for row in db.execute('SELECT * FROM delivery_jobs'):
            if db.execute('SELECT 1 FROM restore_deleted WHERE id=?',(row['draft_id'],)).fetchone():
                db.execute('DELETE FROM delivery_jobs WHERE id=?',(row['id'],));continue
            status=row['status']
            if status in ('QUEUED','RESERVED'):status='CANCELLED'
            elif status=='CALLING':status='UNKNOWN'
            db.execute('UPDATE delivery_jobs SET status=? WHERE id=?',(status,row['id']))
            db.execute("UPDATE quota_usage SET status=? WHERE job_id=? AND status='RESERVED'",('UNKNOWN' if status=='UNKNOWN' else 'RELEASED',row['id']))
        db.execute("INSERT OR REPLACE INTO quota_usage SELECT * FROM present.quota_usage WHERE status IN ('ACCEPTED','UNKNOWN')")
        db.execute("INSERT OR REPLACE INTO settings SELECT * FROM present.settings WHERE key LIKE '%_budget'")
        for key in ('model','embedding','reranker'):
            row=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
            if row:
                value=json.loads(row[0]);value['enabled']=False;db.execute('UPDATE settings SET value=? WHERE key=?',(json.dumps(value),key))
        row=db.execute("SELECT value FROM settings WHERE key='policy'").fetchone();policy=json.loads(row[0]) if row else {};policy['paused']=True
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('policy',json.dumps(policy)))
        db.execute("DELETE FROM settings WHERE key LIKE 'auto_customer:%'")
        from .freshness import STATE_KEY
        db.execute('DELETE FROM settings WHERE key=?', (STATE_KEY,))
        # purge_jobs only needs set membership. Keep large deletion sets in SQLite.
        class Deleted:
            def __contains__(self,value):return bool(db.execute('SELECT 1 FROM restore_deleted WHERE id=?',(value,)).fetchone())
        from .imports import purge_jobs
        purge_jobs(db,contains=Deleted().__contains__)
        db.execute('DELETE FROM import_payloads WHERE job_id IN (SELECT id FROM import_jobs WHERE account_id IN (SELECT id FROM restore_deleted))')
        db.execute('DELETE FROM import_jobs WHERE account_id IN (SELECT id FROM restore_deleted)')
        self.store.log(user,'backup.restored',name,f'deletion replay {removed}; rollback {rollback}',db=db)
        self.progress('sanitize',done,total)
        return removed,safety

    def preserve_safety(self):
        db=self.db;last='';stats={'copied':0,'inserted':0,'identity_revocations':0}
        self.progress('safety',0,0)
        while True:
            rows=db.execute("SELECT * FROM present.records WHERE kind IN ('suppression','identity_link') AND id>? ORDER BY id LIMIT 100",(last,)).fetchall()
            if not rows:break
            for raw in rows:
                record=self.store._decode(raw)
                if db.execute('SELECT 1 FROM restore_deleted WHERE id=?',(record['id'],)).fetchone():continue
                if not db.execute("SELECT 1 FROM records WHERE id=? AND kind='account'",(record['account_id'],)).fetchone():continue
                existing=db.execute('SELECT version,kind FROM records WHERE id=?',(record['id'],)).fetchone()
                if record['kind']=='identity_link':
                    if record.get('status')!='已撤销' or not existing:continue
                    stats['identity_revocations']+=1
                if existing:
                    self.store.put(record['kind'],record,record['account_id'],record['id'],existing['version'],db)
                else:
                    # Store.put accepts IDs only for existing records. Keep the current
                    # refusal's stable ID without turning this into a new business record.
                    db.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?)',tuple(raw))
                    self.store.query.update(record,db)
                stats['copied']+=1;stats['inserted']+=not bool(existing)
            last=rows[-1]['id'];self.progress('safety',stats['copied'],0)
        return stats
