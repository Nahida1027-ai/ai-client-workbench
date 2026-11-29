"""Atomic, versioned internal lead operations. Never creates contact or send jobs."""
import json
import unicodedata
import uuid
from .assignments import serialized,HANDLERS
from .store import now,uid


def migrate(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS lead_commands(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,
      fingerprint TEXT NOT NULL,status TEXT NOT NULL,result TEXT NOT NULL,created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS lead_command_items(command_id TEXT,lead_id TEXT,account_id TEXT,
      PRIMARY KEY(command_id,lead_id));
    CREATE INDEX IF NOT EXISTS ix_lead_command_root ON lead_command_items(lead_id,command_id);
    ''')


def remove_record(db,record_id):
    commands=[r[0] for r in db.execute('SELECT command_id FROM lead_command_items WHERE lead_id=?',(record_id,))]
    for command in commands:
        db.execute('DELETE FROM lead_commands WHERE id=?',(command,))
        db.execute('DELETE FROM lead_command_items WHERE command_id=?',(command,))


class LeadOps:
    def __init__(self,core):self.core=core;self.store=core.store
    def operator(self,user):
        if self.core.systems.is_actor(user):raise PermissionError('系统任务不能执行交互批量操作')
        fresh=self.core.current_user(user['id'])
        if fresh['role'] not in ('所有者','运营'):raise PermissionError('需要所有者或运营处理线索')
        return fresh
    def eligible(self,member,accounts):
        return bool(member and member['active'] and member['role'] in HANDLERS and
          (member['role']=='所有者' or set(accounts)<=set(json.loads(member['accounts']))))
    @serialized
    def candidates(self,user,accounts):
        user=self.operator(user)
        if not isinstance(accounts,list) or not 1<=len(accounts)<=100 or any(not isinstance(a,str) for a in accounts):raise ValueError('请选择1至100个获准账号')
        accounts=list(dict.fromkeys(accounts))
        for account in accounts:self.core.check_account(user,account)
        with self.store.connect() as db:return [{'id':m['id'],'name':m['name'],'role':m['role']} for m in db.execute('SELECT * FROM users ORDER BY name') if self.eligible(m,accounts)]
    def normalize(self,data):
        try:command=uuid.UUID(data.get('command_id','')).hex
        except (ValueError,TypeError,AttributeError):raise ValueError('请使用有效的操作编号') from None
        items=data.get('items');operation=data.get('operation');reason=data.get('reason','')
        if not isinstance(reason,str):raise ValueError('操作理由必须是文字')
        reason=reason.strip()
        if not isinstance(items,list) or not 1<=len(items)<=100:raise ValueError('每批请选择1至100条线索')
        clean=[]
        for item in items:
            if not isinstance(item,dict) or not isinstance(item.get('id'),str) or not item['id'] or type(item.get('version')) is not int or item['version']<1:raise ValueError('每条线索必须带有效ID及版本')
            clean.append({'id':item['id'],'version':item['version']})
        if len({r['id'] for r in clean})!=len(clean):raise ValueError('同一批不能重复选择线索')
        if not 8<=len(reason)<=300:raise ValueError('请填写8至300字操作理由')
        result={'command_id':command,'operation':operation,'items':sorted(clean,key=lambda r:r['id']),'reason':reason}
        if operation=='assign':
            target=data.get('owner_id','')
            if not isinstance(target,str):raise ValueError('请选择处理成员或退回待分配')
            result['owner_id']=target
        elif operation=='tags':
            values=data.get('tags');mode=data.get('tag_mode')
            if mode not in ('add','remove') or not isinstance(values,list) or not 1<=len(values)<=20 or any(not isinstance(t,str) for t in values):raise ValueError('请选择增加或移除1至20个业务标签')
            tags=sorted(set(unicodedata.normalize('NFKC',t).strip() for t in values))
            if any(not 1<=len(t)<=24 or any(unicodedata.category(c).startswith('C') for c in t) for t in tags):raise ValueError('每个标签须为1至24字且不能含控制字符')
            result.update(tags=tags,tag_mode=mode)
        elif operation=='review':
            if data.get('status') not in ('已确认','已排除','待复核'):raise ValueError('请选择有效复核结论')
            result['status']=data['status']
        else:raise ValueError('仅支持分配、业务标签和复核')
        return result
    def history(self,user,lead,operation,reason,detail):
        return (lead.get('work_history',[])+[{'at':now(),'actor':user['name'],'operation':operation,'reason':reason,'detail':detail}])[-100:]
    def review(self,user,lead,status,reason,db):
        if status not in ('已确认','已排除','待复核') or not isinstance(reason,str) or not 1<=len(reason.strip())<=3000:raise ValueError('请选择有效结论并填写不超过3000字的理由')
        lead=dict(lead,status=status,review=reason)
        lead['review_history']=lead.get('review_history',[])+[{'at':now(),'by':user['name'],'status':status,'reason':reason}]
        if status=='已确认' and not lead.get('confirmed_at'):lead['confirmed_at']=now()
        lead['work_history']=self.history(user,lead,'review',reason,status)
        saved=self.store.put('lead',lead,lead['account_id'],lead['id'],lead['version'],db=db)
        if status=='已确认':self.core.apply_rules(user,saved,db=db)
        return saved
    @serialized
    def apply(self,user,data):
        user=self.operator(user);self.core.access.reauthenticate(user,data.get('reauth_password',''))
        request=self.normalize(data);command=request['command_id']
        fingerprint=self.store.query.tag('lead-command',json.dumps(request,ensure_ascii=False,sort_keys=True))
        with self.store.connect() as db:
            records=[self.store.get(item['id'],db) for item in request['items']]
            for lead in records:
                if lead['kind']!='lead':raise ValueError('批量操作只能处理线索')
                self.core.check_account(user,lead['account_id'])
            previous=db.execute('SELECT * FROM lead_commands WHERE id=?',(command,)).fetchone()
            if previous:
                if previous['user_id']!=user['id']:raise PermissionError('此操作编号不可用')
                if previous['fingerprint']!=fingerprint:raise ValueError('同一操作编号不能用于不同内容')
                if previous['status']!='DONE':raise ValueError('此操作已因恢复而失效，请刷新并重新确认')
                return dict(json.loads(previous['result']),replayed=True)
            if any(lead['version']!=item['version'] for lead,item in zip(records,request['items'])):raise ValueError('选中线索已改变；整批未执行，请刷新后重新选择')
            target=None
            if request['operation']=='assign' and request['owner_id']:
                target=db.execute('SELECT * FROM users WHERE id=?',(request['owner_id'],)).fetchone()
                if not self.eligible(target,[r['account_id'] for r in records]):raise ValueError('处理成员未启用、角色不适用或未获准全部选中账号')
            # Validate every final tag set before the first business write.
            final_tags={}
            if request['operation']=='tags':
                for lead in records:
                    old=set(lead.get('tags',[]));values=set(request['tags'])
                    final_tags[lead['id']]=sorted(old|values if request['tag_mode']=='add' else old-values)
                    if len(final_tags[lead['id']])>20:raise ValueError('每条线索最多20个标签；整批未执行')
            changed=0;versions={}
            for lead in records:
                operation=request['operation'];saved=lead
                if operation=='review':saved=self.review(user,lead,request['status'],request['reason'],db)
                else:
                    update=dict(lead);detail=''
                    if operation=='assign' and (not lead.get('owner_revision') or lead.get('owner_id','')!=request['owner_id']):
                        update.update(owner_id=request['owner_id'],owner_revision=uid(),owner=target['name'] if target else '待分配')
                        detail=lead.get('owner','待分配')+' → '+update['owner']
                    elif operation=='tags' and final_tags[lead['id']]!=sorted(lead.get('tags',[])):
                        update['tags']=final_tags[lead['id']];detail=('增加：' if request['tag_mode']=='add' else '移除：')+'、'.join(request['tags'])
                    if detail:
                        update['work_history']=self.history(user,lead,operation,request['reason'],detail)
                        saved=self.store.put('lead',update,lead['account_id'],lead['id'],lead['version'],db=db)
                changed+=saved['version']!=lead['version'];versions[lead['id']]=saved['version']
                if saved['version']!=lead['version']:self.store.log(user,'lead.bulk_'+operation,lead['id'],'内部操作；未授予联系或会话权限',db=db)
                db.execute('INSERT INTO lead_command_items VALUES (?,?,?)',(command,lead['id'],lead['account_id']))
            result={'command_id':command,'operation':request['operation'],'count':len(records),'changed':changed,'versions':versions,'completed_at':now(),'replayed':False}
            db.execute('INSERT INTO lead_commands VALUES (?,?,?,?,?,?)',(command,user['id'],fingerprint,'DONE',json.dumps(result,ensure_ascii=False),now()))
        return result
    def member_changed(self,db,user,member_id):
        member=db.execute('SELECT * FROM users WHERE id=?',(member_id,)).fetchone()
        for row in db.execute("SELECT r.* FROM records r JOIN record_index i ON i.record_id=r.id WHERE r.kind='lead' AND i.owner_id=?",(member_id,)).fetchall():
            lead=self.store._decode(row)
            if self.eligible(member,[lead['account_id']]) or lead.get('owner_id')!=member_id:continue
            update=dict(lead,owner_id='',owner_revision=uid(),owner='待分配')
            update['work_history']=self.history(user,lead,'assign','处理成员的启用状态、角色或账号权限已撤销','退回待分配')
            self.store.put('lead',update,lead['account_id'],lead['id'],lead['version'],db=db)
            self.store.log(user,'lead.owner_revoked',lead['id'],db=db)
    def snapshot(self,db):
        return {'owners':{r['record_id']:r['owner_id'] for r in db.execute("SELECT record_id,owner_id FROM record_index WHERE owner_revision!=''")},
          'commands':[tuple(r) for r in db.execute('SELECT * FROM lead_commands')],
          'items':[tuple(r) for r in db.execute('SELECT * FROM lead_command_items')]}
    def restored_owner(self,db,lead,state):
        if lead['id'] not in state['owners'] and not lead.get('owner_revision'):return lead,False
        target=state['owners'].get(lead['id'],'');member=db.execute('SELECT * FROM users WHERE id=?',(target,)).fetchone() if target else None
        if not self.eligible(member,[lead['account_id']]):target='';member=None
        return dict(lead,owner_id=target,owner_revision=uid(),owner=member['name'] if member else '待分配'),True
    def restore_commands(self,db,state):
        db.execute('DELETE FROM lead_commands');db.execute('DELETE FROM lead_command_items')
        items={}
        for row in state['items']:items.setdefault(row[0],[]).append(row)
        for command in state['commands']:
            refs=items.get(command[0],[])
            if not refs or any(not db.execute("SELECT 1 FROM records WHERE id=? AND kind='lead' AND account_id=?",(r[1],r[2])).fetchone() for r in refs):continue
            values=list(command);values[3]='RESTORED';db.execute('INSERT INTO lead_commands VALUES (?,?,?,?,?,?)',values)
            db.executemany('INSERT INTO lead_command_items VALUES (?,?,?)',refs)

    def restored_owner_from_db(self,db,lead):
        row=db.execute("SELECT owner_id FROM present.record_index WHERE record_id=? AND owner_revision!=''",(lead['id'],)).fetchone()
        if not row and not lead.get('owner_revision'):return lead,False
        target=row[0] if row else '';member=db.execute('SELECT * FROM users WHERE id=?',(target,)).fetchone() if target else None
        if not self.eligible(member,[lead['account_id']]):target='';member=None
        return dict(lead,owner_id=target,owner_revision=uid(),owner=member['name'] if member else '待分配'),True

    def restore_commands_from_db(self,db):
        db.execute('DELETE FROM lead_commands');db.execute('DELETE FROM lead_command_items')
        db.execute('''INSERT INTO lead_commands SELECT c.id,c.user_id,c.fingerprint,'RESTORED',c.result,c.created_at
          FROM present.lead_commands c WHERE EXISTS (SELECT 1 FROM present.lead_command_items x WHERE x.command_id=c.id)
          AND NOT EXISTS (SELECT 1 FROM present.lead_command_items x WHERE x.command_id=c.id AND NOT EXISTS
            (SELECT 1 FROM records r WHERE r.id=x.lead_id AND r.kind='lead' AND r.account_id=x.account_id))''')
        db.execute('INSERT INTO lead_command_items SELECT x.* FROM present.lead_command_items x JOIN lead_commands c ON c.id=x.command_id')
