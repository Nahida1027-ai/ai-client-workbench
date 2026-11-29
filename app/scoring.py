"""Account-scoped, immutable published scoring policies and encrypted evaluations."""
import hashlib
import json
from copy import deepcopy
from .assignments import serialized
from .security import protect,unprotect
from .store import now,uid
from .privacy import mask_nested


def migrate(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS score_profiles(account_id TEXT PRIMARY KEY,version TEXT NOT NULL,
      active_revision TEXT NOT NULL,draft TEXT NOT NULL,updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS score_revisions(revision TEXT PRIMARY KEY,account_id TEXT NOT NULL,
      number INTEGER NOT NULL,payload TEXT NOT NULL,UNIQUE(account_id,number));
    CREATE TABLE IF NOT EXISTS score_evaluations(id INTEGER PRIMARY KEY AUTOINCREMENT,
      lead_id TEXT NOT NULL,source_id TEXT NOT NULL,account_id TEXT NOT NULL,payload TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_score_eval_lead ON score_evaluations(lead_id,id);
    CREATE INDEX IF NOT EXISTS ix_score_eval_source ON score_evaluations(source_id);
    CREATE INDEX IF NOT EXISTS ix_score_eval_account ON score_evaluations(account_id);
    CREATE TABLE IF NOT EXISTS score_regrade_jobs(account_id TEXT PRIMARY KEY,id TEXT NOT NULL,
      revision TEXT NOT NULL,status TEXT NOT NULL,cursor TEXT NOT NULL,examined INTEGER NOT NULL,
      updated INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_score_regrade_queue ON score_regrade_jobs(status,updated_at,account_id);
    ''')


def remove_record(db,record_id):
    for field in ('lead_id','source_id','account_id'):
        db.execute('DELETE FROM score_evaluations WHERE '+field+'=?',(record_id,))
    db.execute('DELETE FROM score_profiles WHERE account_id=?',(record_id,))
    db.execute('DELETE FROM score_revisions WHERE account_id=?',(record_id,))
    db.execute('DELETE FROM score_regrade_jobs WHERE account_id=?',(record_id,))


def encoded(value):return protect(json.dumps(value,ensure_ascii=False,sort_keys=True))
def decoded(value):return json.loads(unprotect(value))
def fingerprint(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class ScoringPolicies:
    def __init__(self,core):self.core=core;self.store=core.store
    def member(self,user,account_id,write=False):
        if self.core.systems.is_actor(user):raise PermissionError('系统任务不能管理或浏览评分规则')
        if not isinstance(account_id,str) or not account_id or len(account_id)>128:raise ValueError('请选择有效的经营账号')
        fresh=self.core.current_user(user['id'])
        if fresh['role'] not in (('所有者',) if write else ('所有者','运营')):
            raise PermissionError('评分规则由所有者管理，运营可查看和预览')
        self.core.check_account(fresh,account_id)
        return fresh
    def profile(self,db,account_id):
        row=db.execute('SELECT * FROM score_profiles WHERE account_id=?',(account_id,)).fetchone()
        return dict(row) if row else {'account_id':account_id,'version':'initial','active_revision':'','draft':'','updated_at':''}
    def revision(self,db,account_id,revision):
        if not isinstance(revision,str) or not revision or len(revision)>128:raise ValueError('请选择有效的评分版本')
        row=db.execute('SELECT number,payload FROM score_revisions WHERE revision=? AND account_id=?',(revision,account_id)).fetchone()
        if not row:raise ValueError('此账号的评分版本不存在')
        return self.checked_revision(revision,row['number'],row['payload'])
    def checked_revision(self,revision,number,payload):
        value=decoded(payload)
        from .scoring_rules import normalize_policy
        if (not isinstance(value,dict) or value.get('revision')!=revision or type(value.get('number')) is not int or value['number']!=number or number<1
                or value.get('config')!=normalize_policy(value.get('config')) or fingerprint(value['config'])!=value.get('config_sha256')):
            raise ValueError('评分规则版本校验失败，请使用有效备份')
        return value
    @serialized
    def state(self,user,account_id):
        self.member(user,account_id)
        from .scoring_rules import presets
        with self.store.connect() as db:
            current=self.profile(db,account_id)
            return {'account_id':account_id,'version':current['version'],
              'active':self.revision(db,account_id,current['active_revision']) if current['active_revision'] else None,
              'draft':decoded(current['draft']) if current['draft'] else None,'presets':presets(),
              'regrade':self.regrade_status(db,account_id)}
    def changing(self,user,data,db):
        user=self.member(user,data.get('account_id'),True)
        self.core.access.reauthenticate(user,data.get('reauth_password',''))
        current=self.profile(db,data['account_id'])
        if not isinstance(data.get('version'),str) or data['version']!=current['version']:
            raise ValueError('评分规则已改变，请刷新后重新确认')
        return user,current
    def reason(self,data):
        reason=data.get('reason','')
        if not isinstance(reason,str) or not 8<=len(reason.strip())<=300:raise ValueError('请填写8至300字的规则变更理由')
        return reason.strip()
    def put_profile(self,db,current,draft,active=None):
        db.execute('INSERT OR REPLACE INTO score_profiles VALUES (?,?,?,?,?)',
          (current['account_id'],uid(),current['active_revision'] if active is None else active,
           encoded(draft) if draft is not None else '',now()))
    @serialized
    def save(self,user,data):
        from .scoring_rules import normalize_policy
        with self.store.connect() as db:
            user,current=self.changing(user,data,db);config=normalize_policy(data.get('config'))
            self.put_profile(db,current,config)
            self.store.log(user,'scoring.draft_saved',current['account_id'],db=db)
        return self.state(user,current['account_id'])
    @serialized
    def publish(self,user,data):
        from .scoring_rules import normalize_policy
        regrade_existing = data.get('regrade_existing', False)
        if type(regrade_existing) is not bool:
            raise ValueError('重评已有线索选项必须为布尔值')
        with self.store.connect() as db:
            user,current=self.changing(user,data,db);reason=self.reason(data)
            if not current['draft']:raise ValueError('请先保存评分规则草稿')
            config=normalize_policy(decoded(current['draft']))
            number=db.execute('SELECT COALESCE(MAX(number),0)+1 FROM score_revisions WHERE account_id=?',(current['account_id'],)).fetchone()[0]
            revision=uid();value={'revision':revision,'number':number,'config':config,'published_at':now(),
              'reason':reason,'published_by':user['name'],'config_sha256':fingerprint(config)}
            db.execute('INSERT INTO score_revisions VALUES (?,?,?,?)',(revision,current['account_id'],number,encoded(value)))
            self.put_profile(db,current,None,revision)
            self.store.log(user,'scoring.published',current['account_id'],f'规则版本 {number}; {reason}',db=db)
            db.execute("UPDATE score_regrade_jobs SET status='superseded',updated_at=? WHERE account_id=? AND status IN ('queued','failed')",
                       (now(), current['account_id']))
            if regrade_existing:
                self.queue_regrade(db, user, current['account_id'], revision)
        return self.state(user,current['account_id'])

    def regrade_status(self, db, account_id):
        row = db.execute('''SELECT j.id,j.revision,r.number,j.status,j.examined,j.updated,j.created_at,j.updated_at
            FROM score_regrade_jobs j JOIN score_revisions r ON r.revision=j.revision AND r.account_id=j.account_id
            WHERE j.account_id=?''', (account_id,)).fetchone()
        if not row:
            return None
        status = dict(row)
        if status['status'] == 'queued' and not self.core.systems.grant(account_id, 'source.analyze', db)['enabled']:
            status['status'] = 'paused'
        return status

    def queue_regrade(self, db, user, account_id, revision):
        job = db.execute('SELECT id,revision,status FROM score_regrade_jobs WHERE account_id=?', (account_id,)).fetchone()
        stamp = now()
        if job and job['revision'] == revision:
            if job['status'] != 'failed':
                return
            db.execute("UPDATE score_regrade_jobs SET status='queued',updated_at=? WHERE id=? AND account_id=?",
                       (stamp, job['id'], account_id))
            self.store.log(user, 'scoring.regrade_retried', account_id, db=db)
            return
        db.execute('INSERT OR REPLACE INTO score_regrade_jobs VALUES (?,?,?,?,?,?,?,?,?)',
                   (account_id, uid(), revision, 'queued', '', 0, 0, stamp, stamp))
        self.store.log(user, 'scoring.regrade_queued', account_id, db=db)

    @serialized
    def start_regrade(self, user, data):
        with self.store.connect() as db:
            user, profile = self.changing(user, data, db)
            revision = profile['active_revision']
            if not revision:
                raise ValueError('请先发布此账号的评分规则')
            self.queue_regrade(db, user, profile['account_id'], revision)
        return self.state(user, profile['account_id'])

    @serialized
    def process_regrades(self, limit=10):
        """Apply one bounded page with its persisted checkpoint."""
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('批量重评的处理上限无效')
        job = None
        try:
            with self.store.connect() as db, self.core.systems.using(db):
                job = db.execute('''SELECT j.* FROM score_regrade_jobs j
                    JOIN score_profiles p ON p.account_id=j.account_id AND p.active_revision=j.revision
                    LEFT JOIN system_grants g ON g.account_id=j.account_id AND g.task='source.analyze'
                    WHERE j.status='queued' AND COALESCE(g.enabled,1)=1
                    ORDER BY j.updated_at,j.account_id LIMIT 1''').fetchone()
                if not job:
                    return 0
                return self.regrade_page(db, job, limit)
        except Exception:
            if job is None:
                raise
            # The page transaction rolled back. Retry starts from its previous checkpoint.
            with self.store.connect() as db:
                db.execute("UPDATE score_regrade_jobs SET status='failed',updated_at=? WHERE id=? AND account_id=?",
                           (now(), job['id'], job['account_id']))
            return 0

    def regrade_page(self, db, job, limit):
        account_id = job['account_id']
        snapshot = self.snapshot(account_id, db)
        rows = db.execute("SELECT * FROM records WHERE kind='lead' AND account_id=? AND id>? ORDER BY id LIMIT ?",
                          (account_id, job['cursor'], limit + 1)).fetchall()
        page = rows[:limit]
        updated = 0
        for row in page:
            lead = self.store._decode(row)
            source_row = db.execute("SELECT * FROM records WHERE id=? AND kind='source' AND account_id=?",
                                    (lead.get('source_id'), account_id)).fetchone()
            if not source_row:
                raise ValueError('线索的原始来源已缺失或不在当前账号内')
            source = self.store._decode(source_row)
            actor = self.core.systems.issue('source.analyze', account_id, source['id'])
            self.core.systems.resource(actor, source)
            if lead.get('rule_revision') == job['revision'] and lead.get('source_version') == source['version']:
                continue
            linked = db.execute('SELECT record_id FROM dedup WHERE key=?', ('lead:' + source['id'],)).fetchone()
            if linked and linked['record_id'] != lead['id']:
                raise ValueError('线索与来源关联不一致')
            result = self.score(source, snapshot)
            self.keep_model_evidence(result, lead, source)
            result['contact_status'] = lead.get('contact_status', result['contact_status'])
            result['refresh_reason'] = '批量重评'
            self.core._save_lead_score(db, actor, source, result, lead)
            updated += 1
        cursor = page[-1]['id'] if page else job['cursor']
        status = 'queued' if len(rows) > limit else 'complete'
        db.execute('''UPDATE score_regrade_jobs SET status=?,cursor=?,examined=examined+?,updated=updated+?,updated_at=?
                      WHERE id=? AND account_id=?''', (status, cursor, len(page), updated, now(), job['id'], account_id))
        return updated

    def keep_model_evidence(self, result, lead, source):
        if lead.get('source_version') != source['version'] or not lead.get('model_run_id'):
            return
        fields = ('summary', 'evidence', 'intent', 'is_author_own_need', 'risk_flags', 'confidence', 'model_version', 'model_run_id')
        result.update({key: lead[key] for key in fields if key in lead})
        result['analysis_mode'] = '远程AI提取证据沿用 + 本地规则评分'
        result['model_rule_revision'] = lead.get('model_rule_revision') or lead.get('rule_revision', '')
        if result['grade'] == 'A' and (result.get('is_author_own_need') is not True or result.get('risk_flags')):
            result['grade'] = 'B'
    @serialized
    def restore(self,user,data):
        with self.store.connect() as db:
            user,current=self.changing(user,data,db);reason=self.reason(data)
            revision=self.revision(db,current['account_id'],data.get('revision',''))
            self.put_profile(db,current,revision['config'])
            self.store.log(user,'scoring.restored_to_draft',current['account_id'],f'来源版本 {revision["number"]}; {reason}',db=db)
        return self.state(user,current['account_id'])
    def page_args(self,before,limit):
        if type(before) is not int or before<0 or type(limit) is not int or not 1<=limit<=100:raise ValueError('历史分页参数无效')
    @serialized
    def revisions(self,user,account_id,before=0,limit=30):
        self.member(user,account_id);self.page_args(before,limit)
        with self.store.connect() as db:
            rows=db.execute('SELECT revision,number,payload FROM score_revisions WHERE account_id=?'+(' AND number<?' if before else '')+' ORDER BY number DESC LIMIT ?',
                [account_id]+([before] if before else [])+[limit+1]).fetchall()
        return {'items':[self.checked_revision(r['revision'],r['number'],r['payload']) for r in rows[:limit]],'next_before':rows[limit-1]['number'] if len(rows)>limit else None}
    @serialized
    def preview(self,user,data):
        from .scoring_rules import normalize_policy,evaluate
        self.member(user,data.get('account_id'))
        source=data.get('source')
        if not isinstance(source,dict) or set(source)-{'content_text','source_type','occurred_at'}:raise ValueError('预览仅接受正文、来源类型和发生时间')
        text=source.get('content_text')
        if not isinstance(text,str) or not 1<=len(text.strip())<=30000:raise ValueError('请输入1至30000字的预览正文')
        from .service import SCHEMAS,valid_time
        if source.get('source_type') not in SCHEMAS['source']['fields']['source_type'][3]:raise ValueError('请选择有效来源类型')
        source=dict(source,occurred_at=valid_time(source.get('occurred_at',''),'原文时间'))
        return mask_nested(dict(evaluate(source,normalize_policy(data.get('config'))),preview=True))
    def snapshot(self,account_id,db=None):
        # Trusted scoring pipeline only. Its caller validates the bound source and
        # system/member scope before entry and again before committing the effect.
        if db is None:
            with self.store.connect() as connection:return self.snapshot(account_id,connection)
        current=self.profile(db,account_id)
        if current['active_revision']:
            value=self.revision(db,account_id,current['active_revision'])
            return {'revision':value['revision'],'number':value['number'],'config':value['config'],'config_sha256':value['config_sha256'],'engine':'policy-2.0'}
        row=db.execute("SELECT value FROM settings WHERE key='business'").fetchone()
        config=json.loads(row[0]) if row else {}
        digest=fingerprint(config)
        return {'revision':'legacy:'+digest,'number':0,'config':config,'config_sha256':digest,'engine':'legacy-1.0'}
    def score(self,source,snapshot):
        if snapshot['engine']=='legacy-1.0':
            from .analysis import score_source
            result=score_source(source,snapshot['config'])
        else:
            from .scoring_rules import evaluate
            result=evaluate(source,snapshot['config'])
        result.update(rule_revision=snapshot['revision'],rule_version=('1.0' if not snapshot['number'] else str(snapshot['number'])),
          engine_version=snapshot['engine'],policy_snapshot=deepcopy(snapshot['config']),policy_sha256=snapshot['config_sha256'],
          source_version=source['version'],evaluated_at=now(),model_version='')
        return result
    def record(self,db,lead,source):
        fields=('score','grade','components','evidence','summary','matched_terms','excluded_terms','confidence','analysis_mode',
          'negative','inquiry','contact_status','intent_category','intent_label','signals','missing_fields','engine_version','rule_revision',
          'rule_version','model_version','model_run_id','model_rule_revision','intent','is_author_own_need','risk_flags','policy_snapshot','policy_sha256','source_version','evaluated_at','refresh_reason')
        value={k:lead[k] for k in fields if k in lead}
        value.update(source_id=source['id'],source_sha256=hashlib.sha256(source['content_text'].encode()).hexdigest(),
          review_status=lead.get('status','待复核'),review_label=lead.get('review',''))
        db.execute('INSERT INTO score_evaluations(lead_id,source_id,account_id,payload) VALUES (?,?,?,?)',
          (lead['id'],source['id'],lead['account_id'],encoded(value)))
    @serialized
    def evaluations(self,user,lead_id,before=0,limit=30):
        if self.core.systems.is_actor(user):raise PermissionError('系统任务不能浏览评分历史')
        user=self.core.current_user(user['id']);lead=self.core.get(user,lead_id)
        if lead['kind']!='lead':raise ValueError('请选择线索记录')
        self.member(user,lead['account_id']);self.page_args(before,limit)
        with self.store.connect() as db:
            rows=db.execute('SELECT id,payload FROM score_evaluations WHERE lead_id=? AND account_id=?'+(' AND id<?' if before else '')+' ORDER BY id DESC LIMIT ?',
              [lead_id,lead['account_id']]+([before] if before else [])+[limit+1]).fetchall()
        return {'items':[mask_nested(dict(decoded(r['payload']),id=r['id'])) for r in rows[:limit]],'next_before':rows[limit-1]['id'] if len(rows)>limit else None}
    def validate_restore(self,db):
        from .scoring_rules import normalize_policy
        for table in ('score_profiles','score_revisions','score_evaluations'):
            if db.execute('SELECT 1 FROM '+table+" p LEFT JOIN records a ON a.id=p.account_id AND a.kind='account' WHERE a.id IS NULL LIMIT 1").fetchone():
                raise ValueError('备份评分记录缺少所属账号')
        if db.execute('''SELECT 1 FROM score_evaluations e
            LEFT JOIN records l ON l.id=e.lead_id AND l.kind='lead' AND l.account_id=e.account_id
            LEFT JOIN records s ON s.id=e.source_id AND s.kind='source' AND s.account_id=e.account_id
            WHERE l.id IS NULL OR s.id IS NULL LIMIT 1''').fetchone():
            raise ValueError('备份评分历史的来源、线索或账号关联无效')
        for row in db.execute('SELECT revision,number,payload FROM score_revisions'):
            self.checked_revision(row['revision'],row['number'],row['payload'])
        for row in db.execute('SELECT * FROM score_profiles'):
            if row['draft']:
                config=decoded(row['draft'])
                if config!=normalize_policy(config):raise ValueError('备份评分草稿格式无效')
            if row['active_revision']:self.revision(db,row['account_id'],row['active_revision'])
        for row in db.execute('SELECT source_id,payload FROM score_evaluations'):
            value=decoded(row['payload'])
            if (not isinstance(value,dict) or value.get('source_id')!=row['source_id']
                    or not isinstance(value.get('policy_snapshot'),dict)
                    or fingerprint(value['policy_snapshot'])!=value.get('policy_sha256')):
                raise ValueError('备份评分历史的规则快照校验失败')
    def restore_current(self,db):
        # Preserve the current owner's active policy and unpublished draft across
        # a data restore, while retaining any older immutable versions referenced
        # by restored score evidence. Deleted accounts must not be resurrected.
        conflicts=db.execute('''SELECT 1 FROM score_revisions old JOIN present.score_revisions current
          ON old.account_id=current.account_id AND old.number=current.number
          WHERE old.revision!=current.revision OR old.payload!=current.payload LIMIT 1''').fetchone()
        # DPAPI encrypts identical values differently; compare decoded values when
        # both copies hold the same immutable ID instead of comparing ciphertext.
        if conflicts:
            for row in db.execute('''SELECT old.revision AS old_id,current.revision AS new_id,old.payload AS old_value,current.payload AS new_value
              FROM score_revisions old JOIN present.score_revisions current ON old.account_id=current.account_id AND old.number=current.number'''):
                if row['old_id']!=row['new_id'] or decoded(row['old_value'])!=decoded(row['new_value']):
                    raise ValueError('备份中的评分规则版本与当前版本冲突，已拒绝恢复')
        db.execute('DELETE FROM score_regrade_jobs')
        db.execute('DELETE FROM score_profiles')
        db.execute("INSERT INTO score_profiles SELECT p.* FROM present.score_profiles p JOIN records a ON a.id=p.account_id AND a.kind='account'")
        db.execute("INSERT OR IGNORE INTO score_revisions SELECT p.* FROM present.score_revisions p JOIN records a ON a.id=p.account_id AND a.kind='account'")
        for row in db.execute('SELECT account_id,active_revision FROM score_profiles').fetchall():
            if row['active_revision']:self.revision(db,row['account_id'],row['active_revision'])
            db.execute('UPDATE score_profiles SET version=? WHERE account_id=?',(uid(),row['account_id']))
