"""Conversation ownership is a separate, authoritative authorization domain."""
from functools import wraps
import json
from .security import protect
from .store import now,uid

RELATED={'conversation','draft','activity','auto_eval','delivery'}
DERIVED=RELATED-{'conversation','delivery'}
HANDLERS={'所有者','运营','客服'}


def serialized(method):
    @wraps(method)
    def call(self,*args,**kwargs):
        with self.store.lock:return method(self,*args,**kwargs)
    return call


def migrate(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS conversation_assignments(conversation_id TEXT PRIMARY KEY,
      account_id TEXT NOT NULL,assignee_id TEXT NOT NULL,revision TEXT NOT NULL,
      identity_tag TEXT NOT NULL,updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_conversation_assignee ON conversation_assignments(assignee_id,account_id,conversation_id);
    CREATE TABLE IF NOT EXISTS conversation_access(record_id TEXT PRIMARY KEY,
      conversation_id TEXT NOT NULL,account_id TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_conversation_access_root ON conversation_access(conversation_id,record_id);
    CREATE TABLE IF NOT EXISTS assignment_history(id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL,
      account_id TEXT NOT NULL,actor_id TEXT NOT NULL,from_id TEXT NOT NULL,to_id TEXT NOT NULL,
      revision TEXT NOT NULL,reason TEXT NOT NULL,created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_assignment_history ON assignment_history(conversation_id,created_at,id);
    CREATE TABLE IF NOT EXISTS care_access_epochs(user_id TEXT PRIMARY KEY,revision TEXT NOT NULL);
    ''')


def index_record(index,record,db):
    kind=record['kind'];root=record['id'] if kind=='conversation' else record.get('conversation_id','')
    if kind=='conversation':
        tag=index.tag('conversation-identity:'+record['account_id'],record.get('identity',''))
        db.execute('INSERT OR IGNORE INTO conversation_assignments VALUES (?,?,?,?,?,?)',
          (root,record['account_id'],'','unassigned:'+root,tag,now()))
        db.execute('UPDATE conversation_assignments SET identity_tag=? WHERE conversation_id=?',(tag,root))
    if kind=='conversation' or kind in DERIVED:
        db.execute('INSERT OR REPLACE INTO conversation_access VALUES (?,?,?)',(record['id'],root,record['account_id']))


def remove_record(db,record_id):
    row=db.execute('SELECT assignee_id FROM conversation_assignments WHERE conversation_id=?',(record_id,)).fetchone()
    if row and row[0]:bump(db,row[0])
    db.execute('DELETE FROM conversation_access WHERE record_id=? OR conversation_id=?',(record_id,record_id))
    db.execute('DELETE FROM conversation_assignments WHERE conversation_id=?',(record_id,))
    db.execute('DELETE FROM assignment_history WHERE conversation_id=?',(record_id,))


def bump(db,member):
    if member:db.execute('INSERT OR REPLACE INTO care_access_epochs VALUES (?,?)',(member,uid()))


class Assignments:
    def __init__(self,core):self.core=core;self.store=core.store

    def care(self,user):return not self.core.systems.is_actor(user) and user['role']=='客服'

    def root(self,record,db=None):
        if record['kind']=='conversation':return record
        if record['kind']=='delivery':record=self.store.get(record['draft_id'],db)
        root=self.store.get(record.get('conversation_id',''),db)
        if root['kind']!='conversation' or root['account_id']!=record['account_id']:
            raise PermissionError('会话关联证据不一致')
        return root

    def info(self,conversation,db):
        row=db.execute('SELECT * FROM conversation_assignments WHERE conversation_id=?',(conversation['id'],)).fetchone()
        if row:
            if row['account_id']!=conversation['account_id']:raise PermissionError('会话分派账号不一致')
            return dict(row)
        return {'conversation_id':conversation['id'],'account_id':conversation['account_id'],
          'assignee_id':'','revision':'unassigned:'+conversation['id'],'updated_at':''}

    @serialized
    def check(self,user,record):
        if not self.care(user) or record['kind'] not in RELATED:return
        fresh=self.core.current_user(user['id'])
        if fresh['role']!='客服':raise PermissionError('成员权限已改变，请重新打开页面')
        with self.core.systems.connection() as db:
            root=self.root(record,db);self.core.check_account(fresh,root['account_id'])
            if self.info(root,db)['assignee_id']!=fresh['id']:
                raise PermissionError('此会话未分派给你，或已经转派，请刷新列表')

    def can_read(self,user,record):
        try:self.check(user,record);return True
        except (PermissionError,ValueError):return False

    def check_identity(self,user,account,identity):
        if not self.care(user):return
        tag=self.store.query.tag('conversation-identity:'+account,identity)
        with self.store.connect() as db:
            assigned=db.execute('SELECT 1 FROM conversation_assignments ca JOIN records r ON r.id=ca.conversation_id AND r.kind=\'conversation\' AND r.account_id=ca.account_id WHERE ca.assignee_id=? AND ca.account_id=? AND ca.identity_tag=? LIMIT 1',(user['id'],account,tag)).fetchone()
        if not assigned:raise PermissionError('客服只能为本人当前获派会话的接收对象登记联系政策')

    def scope(self,user,kind,alias='r'):
        if not self.care(user) or kind not in RELATED:return '',[]
        root=alias+'.id' if kind=='conversation' else ('ca.conversation_id' if kind=='delivery' else 'cx.conversation_id')
        relation=''
        if kind=='delivery':relation=' JOIN conversation_access cx ON cx.conversation_id=ca.conversation_id AND cx.record_id='+alias+'.draft_id AND cx.account_id='+alias+'.account_id'
        elif kind!='conversation':relation=' JOIN conversation_access cx ON cx.conversation_id=ca.conversation_id AND cx.record_id='+alias+'.id AND cx.account_id='+alias+'.account_id'
        return (' AND EXISTS (SELECT 1 FROM conversation_assignments ca'+relation+
          ' WHERE ca.conversation_id='+root+' AND ca.account_id='+alias+'.account_id AND ca.assignee_id=?)'),[user['id']]

    def epoch(self,user):
        if not self.care(user):return ''
        with self.store.connect() as db:row=db.execute('SELECT revision FROM care_access_epochs WHERE user_id=?',(user['id'],)).fetchone()
        return row[0] if row else ''

    def index_pending(self,user,kind,account_id,db):
        if not self.care(user) or kind not in DERIVED|{'delivery'}:return False
        accounts=[account_id] if account_id else self.core.accounts(user)
        if not accounts:return False
        marks=','.join('?' for _ in accounts)
        if not db.execute('SELECT 1 FROM conversation_assignments WHERE assignee_id=? AND account_id IN ('+marks+') LIMIT 1',[user['id']]+accounts).fetchone():return False
        # During an upgrade, an unindexed legacy derivative has an unknown root.
        # Fail closed until its relation is rebuilt; never return a false empty page.
        kinds=['draft'] if kind=='delivery' else [kind]
        return bool(db.execute('SELECT 1 FROM records r LEFT JOIN conversation_access cx ON cx.record_id=r.id WHERE r.kind=? AND r.account_id IN ('+marks+') AND cx.record_id IS NULL LIMIT 1',kinds+accounts).fetchone())

    def public(self,user,record):
        if record['kind']!='conversation':return record
        from .privacy import mask_text
        with self.store.lock,self.store.connect() as db:
            self.check(user,record);info=self.info(record,db)
            member=db.execute('SELECT name FROM users WHERE id=?',(info['assignee_id'],)).fetchone()
            return dict(record,assignment={'assignee_id':info['assignee_id'],'assignee_name':mask_text(member[0]) if member else '',
              'version':info['revision'],'updated_at':info['updated_at']})

    def operator(self,user):
        if self.core.systems.is_actor(user) or user['role'] not in ('所有者','运营'):
            raise PermissionError('需要所有者或运营分派会话')
        fresh=self.core.current_user(user['id'])
        if fresh['role']!=user['role']:raise PermissionError('成员角色已改变，请重新登录')
        return fresh

    def eligible(self,member,account):
        return bool(member and member['active'] and member['role'] in HANDLERS and
          (member['role']=='所有者' or account in json.loads(member['accounts'])))

    @serialized
    def candidates(self,user,account):
        fresh=self.operator(user);self.core.check_account(fresh,account)
        with self.store.connect() as db:
            return [{'id':r['id'],'name':r['name'],'role':r['role']} for r in db.execute('SELECT * FROM users ORDER BY name') if self.eligible(r,account)]

    def cancel_pending(self,db,conversation_id):
        # Resolve legacy drafts too: a missing rebuilt relation cannot leave queued work alive.
        for row in db.execute("SELECT * FROM delivery_jobs WHERE status IN ('QUEUED','RESERVED') AND account_id=(SELECT account_id FROM records WHERE id=?)",(conversation_id,)).fetchall():
            try:draft=self.store.get(row['draft_id'],db)
            except ValueError:continue
            if draft.get('conversation_id')!=conversation_id:continue
            payload=self.core.delivery._decode(row);payload['reasons']=['会话已重新分派，请由当前处理人重新生成并审核草稿']
            self.core.delivery._update(db,row['id'],'CANCELLED',payload)
            db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=? AND status='RESERVED'",(row['id'],))

    def change(self,db,user,conversation,target,reason,initial=False):
        info=self.info(conversation,db);previous=info['assignee_id'];revision=uid()
        if not initial:
            conversation=dict(conversation,mode='人工接管',control_version=conversation['control_version']+1)
            self.store.put('conversation',conversation,conversation['account_id'],conversation['id'],conversation['version'],db=db)
            self.cancel_pending(db,conversation['id'])
        db.execute('UPDATE conversation_assignments SET assignee_id=?,revision=?,updated_at=? WHERE conversation_id=?',
          (target,revision,now(),conversation['id']))
        for member in {previous,target}:bump(db,member)
        db.execute('INSERT INTO assignment_history VALUES (?,?,?,?,?,?,?,?,?)',
          (uid(),conversation['id'],conversation['account_id'],user['id'],previous,target,revision,protect(reason),now()))
        self.store.log(user,'conversation.assigned',conversation['id'],'分派关系已更新',db=db)

    def initial(self,user,conversation,db):
        if self.care(user):
            self.change(db,user,conversation,user['id'],'客服本人录入的人工咨询',initial=True)

    @serialized
    def assign(self,user,data):
        fresh=self.operator(user);self.core.access.reauthenticate(fresh,data.get('reauth_password',''))
        reason=str(data.get('reason','')).strip();target=data.get('assignee_id','')
        if not 8<=len(reason)<=300 or not isinstance(target,str):raise ValueError('请填写8至300字分派理由并选择处理成员')
        conversation=self.core.get(fresh,data.get('conversation_id',''))
        if conversation['kind']!='conversation':raise ValueError('请选择客服会话')
        with self.store.connect() as db:
            info=self.info(conversation,db)
            if data.get('assignment_version')!=info['revision'] or data.get('conversation_version')!=conversation['version']:
                raise ValueError('会话或分派关系已改变，请刷新后重试')
            member=db.execute('SELECT * FROM users WHERE id=?',(target,)).fetchone() if target else None
            if target and not self.eligible(member,conversation['account_id']):raise ValueError('处理成员未启用、角色不适用或没有此账号权限')
            if target!=info['assignee_id']:self.change(db,fresh,conversation,target,reason)
        return self.core.get(fresh,conversation['id'])

    @serialized
    def history(self,user,conversation_id):
        conversation=self.core.get(user,conversation_id)
        if conversation['kind']!='conversation' or user['role'] not in HANDLERS:raise PermissionError('无权查看会话分派历史')
        from .security import unprotect
        from .privacy import mask_text
        with self.store.connect() as db:
            names={r['id']:r['name'] for r in db.execute('SELECT id,name FROM users')}
            return [{'id':r['id'],'actor':names.get(r['actor_id'],'已移除成员'),
              'from_name':names.get(r['from_id'],'未分派'),'to_name':names.get(r['to_id'],'未分派'),
              'reason':mask_text(unprotect(r['reason'])),'created_at':r['created_at']} for r in db.execute(
                'SELECT * FROM assignment_history WHERE conversation_id=? ORDER BY created_at DESC,id DESC LIMIT 100',(conversation_id,))]

    def member_changed(self,db,user,member_id):
        member=db.execute('SELECT * FROM users WHERE id=?',(member_id,)).fetchone()
        for row in db.execute('SELECT conversation_id,account_id FROM conversation_assignments WHERE assignee_id=?',(member_id,)).fetchall():
            if self.eligible(member,row['account_id']):continue
            conversation=self.store.get(row['conversation_id'],db)
            self.change(db,user,conversation,'','处理成员的账号权限、启用状态或角色已撤销')

    def restore_current(self,store,db,state,records,deleted):
        current={r['conversation_id']:r for r in state['assignments']}
        members={r['id']:r for r in db.execute('SELECT * FROM users')}
        for table in ('conversation_assignments','assignment_history','care_access_epochs'):db.execute('DELETE FROM '+table)
        for record in records:
            if record['kind']!='conversation' or record['id'] in deleted:continue
            index_record(store.query,record,db)
            previous=current.get(record['id']);target=''
            if previous and previous['account_id']==record['account_id'] and self.eligible(members.get(previous['assignee_id']),record['account_id']):target=previous['assignee_id']
            db.execute('UPDATE conversation_assignments SET assignee_id=?,revision=?,updated_at=? WHERE conversation_id=?',(target,uid(),now(),record['id']))
        for row in state['history']:
            root=db.execute('SELECT account_id FROM conversation_assignments WHERE conversation_id=?',(row[1],)).fetchone()
            if root and root[0]==row[2]:db.execute('INSERT INTO assignment_history VALUES (?,?,?,?,?,?,?,?,?)',row)
        for member in members:bump(db,member)

    def restore_from_db(self,store,db,records):
        for table in ('conversation_assignments','assignment_history','care_access_epochs'):db.execute('DELETE FROM '+table)
        for record in records:
            index_record(store.query,record,db)
            previous=db.execute('SELECT * FROM present.conversation_assignments WHERE conversation_id=? AND account_id=?',(record['id'],record['account_id'])).fetchone();target=''
            if previous:
                member=db.execute('SELECT * FROM users WHERE id=?',(previous['assignee_id'],)).fetchone()
                if self.eligible(member,record['account_id']):target=previous['assignee_id']
            db.execute('UPDATE conversation_assignments SET assignee_id=?,revision=?,updated_at=? WHERE conversation_id=?',(target,uid(),now(),record['id']))
        db.execute('''INSERT INTO assignment_history SELECT h.* FROM present.assignment_history h
          JOIN conversation_assignments c ON c.conversation_id=h.conversation_id AND c.account_id=h.account_id''')
        for member in db.execute('SELECT id FROM users'):bump(db,member[0])
