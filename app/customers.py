"""Evidence-backed customer identity associations without transferring channel consent."""
from .store import now


class CustomerLinks:
    def __init__(self,core):self.core=core;self.store=core.store

    def link(self,user,left_id,right_id,evidence):
        self.core.writable(user,'customer')
        if not isinstance(evidence,str) or len(evidence.strip())<8:
            raise ValueError('请填写至少8字的身份核实依据，不能仅凭昵称或头像关联')
        if left_id==right_id:raise ValueError('不能关联客户自身')
        left=self.core.get(user,left_id);right=self.core.get(user,right_id)
        if left['kind']!='customer' or right['kind']!='customer':raise ValueError('请选择两个客户记录')
        key='identity-link:'+'|'.join(sorted((left_id,right_id)))
        with self.store.lock,self.store.connect() as db:
            hit=db.execute('SELECT record_id FROM dedup WHERE key=?',(key,)).fetchone()
            old=self.store.get(hit[0],db) if hit else {}
            record=self.store.put('identity_link',{'name':'已核实客户身份关联','left_customer_id':left_id,'right_customer_id':right_id,
                 'secondary_account_id':right['account_id'],'evidence':evidence.strip(),'reviewed_by':user['name'],
                 'status':'有效','verified_at':now(),'note':'仅关联身份，不授予或转移联系许可'},left['account_id'],old.get('id'),old.get('version'),db)
            db.execute('INSERT OR REPLACE INTO dedup VALUES (?,?)',(key,record['id']))
        self.store.log(user,'customer.identity_linked',record['id'])
        return record

    def unlink(self,user,record_id,reason):
        self.core.writable(user,'customer')
        record=self.core.get(user,record_id)
        if record['kind']!='identity_link' or not str(reason).strip():raise ValueError('请选择身份关联并填写撤销原因')
        record.update(status='已撤销',revoked_by=user['name'],revoked_at=now(),revocation_reason=reason)
        result=self.store.put('identity_link',record,record['account_id'],record_id,record['version'])
        self.store.log(user,'customer.identity_unlinked',record_id)
        return result

    def related(self,user,customer_id):
        start=self.core.get(user,customer_id)
        if start['kind']!='customer':raise ValueError('请选择客户')
        visible={c['id']:c for c in self.core.list(user,'customer')}
        group={customer_id}
        links=self.core.list(user,'identity_link')
        changed=True
        while changed:
            changed=False
            for link in links:
                if link.get('status')!='有效':continue
                pair={link['left_customer_id'],link['right_customer_id']}
                if pair & group and not pair<=group:
                    group|=pair;changed=True
        return [visible[c] for c in group if c in visible]
