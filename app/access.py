"""Role capabilities and explicit, revocable permission to inspect contact data."""
import json
import time
from .privacy import public_record,mask_text

CONTACT_ROLES={'所有者','运营','客服'}
KNOWLEDGE_KINDS={'account','knowledge','fact','faq'}


class AccessControl:
    def __init__(self,core):self.core=core;self.store=core.store;self.failures={}
    def reauthenticate(self,user,password):
        with self.store.lock:
            attempts=[t for t in self.failures.get(user['id'],[]) if t>time.monotonic()-300]
            if len(attempts)>=5:raise ValueError('再次验证失败过多，请5分钟后重试')
            self.failures[user['id']]=attempts+[time.monotonic()]
        try:result=self.core.authenticate(user['name'],password,audit=False)
        except (ValueError,PermissionError):
            self.store.log(user,'security.reauthentication_failed',user['id'])
            raise
        with self.store.lock:self.failures.pop(user['id'],None)
        return result
    def permissions(self,user_id):
        with self.store.connect() as db:return [r[0] for r in db.execute('SELECT permission FROM member_permissions WHERE user_id=?',(user_id,))]
    def read_kind(self,user,kind):
        if self.core.systems.is_actor(user):return self.core.systems.read_kind(user,kind)
        from .service import ROLES
        if user['role'] not in ROLES:raise PermissionError('无效成员角色')
        if user['role']=='知识管理员' and kind not in KNOWLEDGE_KINDS:raise PermissionError('知识管理员仅可读取获准账号的知识、事实与标准问答')
    def can_reveal(self,user):return user['role'] in CONTACT_ROLES and (user['role']=='所有者' or 'contact.view' in self.permissions(user['id']))
    def reveal(self,user,record_id,password,reason):
        user=self.core.current_user(user['id']);reason=str(reason or '').strip()
        if not self.can_reveal(user):raise PermissionError('没有查看完整联系信息的权限，请由所有者分配')
        if not 8<=len(reason)<=300:raise ValueError('请填写8至300字的查看用途，不要在用途中重复联系方式')
        self.reauthenticate(user,password)
        with self.store.lock:
            fresh=self.core.current_user(user['id'])
            if not self.can_reveal(fresh):raise PermissionError('查看权限已撤回')
            record=self.core.get(fresh,record_id);visible=public_record(record)
            fields={key:value for key,value in record.items() if key not in ('contact_present','private_fields') and visible.get(key)!=value}
            if record['kind']=='customer' and record.get('contact'):fields['contact']=record['contact'];fields['contact_basis']=record.get('contact_basis','')
            if not fields:raise ValueError('此记录没有已识别且被隐藏的联系信息')
            self.store.log(fresh,'sensitive.viewed',record_id,mask_text(reason))
            return {'id':record_id,'fields':fields,'display_seconds':60}
    def update_member(self,user,data):
        self.core.owner(user);self.reauthenticate(user,data.get('password',''))
        from .service import ROLES
        with self.store.lock,self.store.connect() as db:
            target=db.execute('SELECT * FROM users WHERE id=?',(data.get('id'),)).fetchone()
            if not target:raise ValueError('成员不存在')
            if target['id']==user['id'] or target['role']=='所有者':raise ValueError('此入口不能修改自己或其他所有者')
            role=data.get('role',target['role'])
            if role not in ROLES or role=='所有者':raise ValueError('请选择运营、客服、知识管理员或审计只读')
            accounts=data.get('accounts',[])
            if not isinstance(accounts,list) or any(not isinstance(a,str) for a in accounts):raise ValueError('账号权限必须为账号ID列表')
            for account in accounts:self.core.check_account(user,account)
            contact=data.get('contact_access') is True
            if contact and role not in CONTACT_ROLES:raise ValueError('此角色不能获授联系信息查看权限')
            db.execute('UPDATE users SET accounts=?,active=?,role=? WHERE id=?',(json.dumps(list(dict.fromkeys(accounts))),int(data.get('active') is True),role,target['id']))
            db.execute('DELETE FROM member_permissions WHERE user_id=?',(target['id'],))
            if contact:db.execute('INSERT INTO member_permissions VALUES (?,?,?)',(target['id'],'contact.view',user['id']))
            self.core.assignments.member_changed(db,user,target['id'])
            self.core.leadops.member_changed(db,user,target['id'])
            self.store.log(user,'user.access_changed',target['id'],f'role={role}; contact.view={contact}',db=db)
            for account in set(accounts)|set(json.loads(target['accounts'])):
                self.store.log(user,'user.access_changed',target['id'],f'role={role}; contact.view={contact}',db=db,account_id=account)
        return {'ok':True}
    def export_sensitive(self,user,data):
        private=data.get('include_sensitive') is True
        if private:
            self.core.owner(user)
            reason=str(data.get('reason','')).strip()
            if not 8<=len(reason)<=300:raise ValueError('导出完整联系信息需要8至300字用途说明')
        return private
    def capabilities(self,user):
        from .service import SCHEMAS
        readable=[];writable=[]
        for kind in SCHEMAS:
            try:self.read_kind(user,kind);readable.append(kind)
            except PermissionError:continue
            try:self.core.writable(user,kind);writable.append(kind)
            except PermissionError:pass
        return {'read_kinds':readable,'write_kinds':writable,'reveal_contact':self.can_reveal(user),
                'manage_members':user['role']=='所有者','audit':user['role'] in ('所有者','审计只读'),'export':user['role']=='所有者'}
