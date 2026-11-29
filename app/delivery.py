"""Durable delivery gateway. No live connector is enabled without integration verification."""
import datetime as dt
import hashlib
import json
from .security import protect,unprotect
from .store import uid,now
from .assignments import serialized


class DeliveryEngine:
    def __init__(self,core):
        self.core=core;self.store=core.store
        self.adapters={} # Registered by trusted application code, never by user-supplied URLs/config.

    @serialized
    def permissions(self,user,data):
        if not self.core.systems.is_actor(user):user=self.core.current_user(user['id'])
        self.core.writable(user,'conversation')
        account=self.core.check_account(user,data.get('account_id',''))
        identity=str(data.get('identity','')).strip();evidence=str(data.get('evidence','')).strip()
        if not identity or len(evidence)<8:raise ValueError('请填写平台用户ID和至少8字的授权证据')
        self.core.assignments.check_identity(user,account['id'],identity)
        purpose=data.get('purpose','service_reply')
        if purpose not in ('service_reply','opt_in_service'):raise ValueError('用途无效')
        from .service import valid_time
        expires=valid_time(data.get('expires_at',''),'许可到期时间',True)
        if expires<=now():raise ValueError('许可到期时间必须在未来')
        result=self.store.put('permission',{'name':'待核验的联系许可','identity':identity,'purpose':purpose,
             'evidence':evidence,'expires_at':expires,'status':'待平台核验','verified':False,
             'application_id':account.get('application_id',''),'recorded_by':user['name']},account['id'])
        self.store.log(user,'permission.evidence_recorded',result['id'])
        return result

    @serialized
    def revoke(self,user,permission_id,reason):
        if not self.core.systems.is_actor(user):user=self.core.current_user(user['id'])
        self.core.writable(user,'conversation');record=self.core.get(user,permission_id)
        self.core.assignments.check_identity(user,record['account_id'],record.get('identity',''))
        if record['kind']!='permission' or not str(reason).strip():raise ValueError('请选择许可并填写撤回原因')
        record.update(status='已撤回',verified=False,revoked_at=now(),revocation_reason=reason)
        result=self.store.put('permission',record,record['account_id'],record['id'],record['version'])
        self.cancel(record['account_id'],record['identity'],'接收方撤回许可')
        self.store.log(user,'permission.revoked',record['id'])
        return result

    def adapter(self,account):return self.adapters.get(account.get('platform'))

    def valid_permission(self,account,conv,purpose):
        if not account.get('application_id'):return None
        return next((p for p in self.store.list('permission',[account['id']]) if p.get('identity')==conv['identity']
          and p.get('purpose')==purpose and p.get('verified') is True and p.get('status')=='有效'
          and p.get('origin')=='official' and p.get('expires_at','')>now()
          and p.get('application_id')==account.get('application_id')),None)

    def reasons(self,user,draft,purpose='service_reply'):
        conv=self.core.get(user,draft['conversation_id']);account=self.core.check_account(user,conv['account_id'])
        reasons=[];adapter=self.adapter(account)
        if not adapter or not adapter.is_verified(account):reasons.append('当前版本尚无已联调验收的平台发送适配器')
        if self.store.setting('policy').get('paused',True):reasons.append('全局外发暂停')
        if account.get('status')!='已授权' or account.get('expires_at','')<=now():reasons.append('账号无有效官方授权')
        if conv.get('origin')!='官方接口':reasons.append('人工会话记录不能证明官方会话许可')
        if conv.get('mode')=='人工接管':reasons.append('会话已人工接管')
        if conv.get('control_version')!=draft.get('control_version'):reasons.append('会话控制版本已改变')
        if any(s['account_id']==conv['account_id'] and s.get('identity')==conv['identity'] for s in self.core.list(user,'suppression')):
            reasons.append('接收方已禁止联系')
        if not self.valid_permission(account,conv,purpose):reasons.append('缺少有效接收方许可')
        if draft.get('automatic'):
            if draft.get('status')!='自动校验通过':reasons.append('自动草稿状态无效')
            reasons.extend(self.core.autocare.validate_automatic(user,draft))
        elif draft.get('status')!='已审核':reasons.append('草稿尚未经过人工审核')
        if not draft.get('text','').strip():reasons.append('草稿正文为空')
        for reference in draft.get('knowledge_refs',[]):
            try:doc=self.store.get(reference['id'])
            except ValueError:reasons.append('引用知识已删除');continue
            if doc['account_id']!=account['id'] or doc.get('status')!='已发布' or doc.get('valid_until','')<=now() or doc['version']!=reference['version']:
                reasons.append('引用知识已变更或失效')
        if adapter and adapter.is_verified(account):
            reasons.extend(adapter.check_window(account,conv,purpose))
        return list(dict.fromkeys(reasons))

    def _decode(self,row):
        data=json.loads(unprotect(row['payload']))
        return dict(data,id=row['id'],kind='delivery',account_id=row['account_id'],status=row['status'],
                    draft_id=row['draft_id'],created_at=row['created_at'],updated_at=row['updated_at'])

    def list(self,user):
        self.core.access.read_kind(user,'delivery')
        allowed=self.core.accounts(user)
        if allowed==[]:return []
        where='1' if allowed is None else 'account_id IN ('+','.join('?' for _ in allowed)+')'
        acl,params=self.core.assignments.scope(user,'delivery','delivery_jobs')
        with self.store.connect() as db:
            if self.core.assignments.index_pending(user,'delivery','',db):raise ValueError('会话关联索引正在准备，请稍后重试')
            rows=db.execute('SELECT * FROM delivery_jobs WHERE '+where+acl+' ORDER BY created_at DESC LIMIT 10000',(allowed or [])+params).fetchall()
        return [self.core.redact(user,self._decode(r)) for r in rows]

    def get(self,user,job_id):
        with self.store.connect() as db:row=db.execute('SELECT * FROM delivery_jobs WHERE id=?',(job_id,)).fetchone()
        if not row:raise ValueError('发送记录不存在')
        self.core.check_account(user,row['account_id'])
        job=self._decode(row);self.core.systems.check_job(user,job)
        return self.core.redact(user,job)

    @serialized
    def request(self,user,draft_id,idempotency_key='',purpose='service_reply'):
        if not self.core.systems.is_actor(user):user=self.core.current_user(user['id'])
        system=self.core.systems.is_actor(user)
        if system:self.core.systems.require(user,'delivery.request')
        else:self.core.writable(user,'conversation')
        draft=self.core.get(user,draft_id)
        if draft['kind']!='draft':raise ValueError('请选择客服草稿')
        if system and draft.get('automatic') is not True:raise PermissionError('系统客服只能提交已准入的标准问答草稿')
        if purpose not in ('service_reply','opt_in_service'):raise ValueError('发送用途无效')
        key=idempotency_key or f'{draft_id}:{draft["version"]}:{purpose}'
        if len(key)>200:raise ValueError('幂等键过长')
        with self.store.lock,self.store.connect() as db:
            old=db.execute('SELECT * FROM delivery_jobs WHERE idempotency_key=?',(key,)).fetchone()
            if old:
                self.core.check_account(user,old['account_id'])
                if old['draft_id']!=draft_id:raise ValueError('幂等键已用于另一条草稿')
                return self._decode(old)
            reasons=self.reasons(user,draft,purpose)
            account=self.store.get(draft['account_id']);conv=self.store.get(draft['conversation_id'])
            permission=self.valid_permission(account,conv,purpose)
            payload={'name':'客服消息发送','purpose':purpose,'requested_by':user['name'],'requester':self.core.systems.requester(user),
               'draft_version':draft['version'],'control_version':conv['control_version'],
               'grant_version':account.get('grant_version'),'permission_id':permission['id'] if permission else '',
               'permission_version':permission['version'] if permission else 0,'reasons':reasons,
               'content_hash':hashlib.sha256(draft['text'].encode()).hexdigest()}
            job_id=uid();status='BLOCKED' if reasons else 'QUEUED'
            db.execute('INSERT INTO delivery_jobs VALUES (?,?,?,?,?,?,?,?)',
                (job_id,draft_id,draft['account_id'],key,status,protect(json.dumps(payload,ensure_ascii=False)),now(),now()))
        self.store.log(user,'delivery.'+status.lower(),job_id)
        return self.get(user,job_id)

    def _update(self,db,job_id,status,data):
        db.execute('UPDATE delivery_jobs SET status=?,payload=?,updated_at=? WHERE id=?',
                   (status,protect(json.dumps(data,ensure_ascii=False)),now(),job_id))

    def cancel_job(self,job_id,reason):
        with self.store.lock,self.store.connect() as db:
            row=db.execute('SELECT * FROM delivery_jobs WHERE id=?',(job_id,)).fetchone()
            if row and row['status'] in ('QUEUED','RESERVED'):
                payload=self._decode(row);payload['reasons']=[reason]
                self._update(db,job_id,'CANCELLED',payload)
                db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=? AND status='RESERVED'",(job_id,))

    def authorization_reasons(self,user,job):
        try:
            if self.core.systems.is_actor(user):self.core.systems.require(user,'delivery.dispatch')
            else:
                fresh=self.core.current_user(user['id']);self.core.writable(fresh,'conversation');self.core.check_account(fresh,job['account_id'])
            self.core.systems.check_requester(job)
        except PermissionError:return ['提交人或系统执行任务的当前权限已失效，请重新审核提交']
        return []

    def dispatch(self,user,job_id):
        job=self.get(user,job_id)
        if job['status']!='QUEUED':return job
        try:draft=self.core.get(user,job['draft_id'])
        except ValueError:
            self.cancel(job['account_id'],None,'草稿已删除');return self.get(user,job_id)
        account=self.store.get(job['account_id']);conv=self.store.get(draft['conversation_id']);adapter=self.adapter(account)
        with self.store.lock,self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=self._decode(db.execute('SELECT * FROM delivery_jobs WHERE id=?',(job_id,)).fetchone())
            if current['status']!='QUEUED':return current
            authorization=self.authorization_reasons(user,current)
            if authorization:
                current['reasons']=authorization;self._update(db,job_id,'CANCELLED',current)
                return dict(current,status='CANCELLED')
            draft=self.store.get(job['draft_id'],db);account=self.store.get(job['account_id'],db)
            conv=self.store.get(draft['conversation_id'],db)
            reasons=self.reasons(user,draft,job['purpose'])
            permission=self.valid_permission(account,conv,job['purpose'])
            if draft['version']!=job['draft_version']:reasons.append('草稿版本已改变')
            if account.get('grant_version')!=job['grant_version']:reasons.append('账号授权版本已改变')
            if not permission or permission['id']!=job['permission_id'] or permission['version']!=job['permission_version']:
                reasons.append('许可版本已改变')
            if reasons:
                current['reasons']=list(dict.fromkeys(reasons));self._update(db,job_id,'CANCELLED',current)
                return dict(current,status='CANCELLED')
            rules=adapter.quota_rules(account,conv,job['purpose'])
            if not rules:
                current['reasons']=['缺少经核实的平台额度规则'];self._update(db,job_id,'BLOCKED',current)
                return dict(current,status='BLOCKED')
            today=now()[:10]
            rules=list(rules)+[{'bucket':f'internal:{account["id"]}:{today}',
                  'limit':int(self.store.setting('policy').get('daily_send_budget',20))}]
            if any(not isinstance(r.get('bucket'),str) or not r['bucket'] or not isinstance(r.get('limit'),int) or r['limit']<1 for r in rules) or len({r['bucket'] for r in rules})!=len(rules):
                current['reasons']=['平台额度规则无效'];self._update(db,job_id,'BLOCKED',current)
                return dict(current,status='BLOCKED')
            rules=[dict(r,bucket=hashlib.sha256(r['bucket'].encode()).hexdigest()) for r in rules]
            for rule in rules:
                used=db.execute("SELECT coalesce(sum(units),0) FROM quota_usage WHERE bucket=? AND status IN ('RESERVED','ACCEPTED','UNKNOWN')",(rule['bucket'],)).fetchone()[0]
                if used+1>int(rule['limit']):
                    current['reasons']=['消息额度已用尽'];self._update(db,job_id,'BLOCKED',current)
                    return dict(current,status='BLOCKED')
            for rule in rules:db.execute('INSERT INTO quota_usage VALUES (?,?,1,?)',(rule['bucket'],job_id,'RESERVED'))
            self._update(db,job_id,'RESERVED',current)
        # A separate check allows a queued cancellation or takeover to win before the network call.
        with self.store.lock,self.store.connect() as db:
            current=self._decode(db.execute('SELECT * FROM delivery_jobs WHERE id=?',(job_id,)).fetchone())
            authorization=self.authorization_reasons(user,current)
            if authorization:
                current['reasons']=authorization;self._update(db,job_id,'CANCELLED',current)
                db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=? AND status='RESERVED'",(job_id,))
                return dict(current,status='CANCELLED')
            draft=self.store.get(job['draft_id'],db)
            fresh_account=self.store.get(job['account_id'],db)
            fresh_conv=self.store.get(draft['conversation_id'],db)
            fresh_permission=self.valid_permission(fresh_account,fresh_conv,job['purpose'])
            changed=draft['version']!=job['draft_version'] or fresh_account.get('grant_version')!=job['grant_version'] or not fresh_permission or fresh_permission['version']!=job['permission_version'] or fresh_permission['id']!=job['permission_id']
            if current['status']!='RESERVED' or changed or self.reasons(user,draft,job['purpose']):
                self._update(db,job_id,'CANCELLED',current);db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=?",(job_id,))
                return dict(current,status='CANCELLED')
            self._update(db,job_id,'CALLING',current)
        try:
            response=adapter.send(account,conv,draft,job_id)
            state=response.get('status','UNKNOWN')
            if state not in ('ACCEPTED','REJECTED','UNKNOWN'):state='UNKNOWN'
        except Exception:
            response={};state='UNKNOWN' # No retries when remote acceptance is ambiguous.
        with self.store.lock,self.store.connect() as db:
            current=self._decode(db.execute('SELECT * FROM delivery_jobs WHERE id=?',(job_id,)).fetchone())
            current.update(external_message_id=str(response.get('message_id',''))[:200],completed_at=now())
            self._update(db,job_id,state,current)
            db.execute('UPDATE quota_usage SET status=? WHERE job_id=?',('RELEASED' if state=='REJECTED' else state,job_id))
            if state=='ACCEPTED' and not current.get('privacy_deleted'):
                self.store.put('activity',{'name':conv['name'],'conversation_id':conv['id'],'draft_id':draft['id'],
                    'type':'官方服务答复','direction':'outbound','content':draft['text'],'occurred_at':current['completed_at'],
                    'origin':'官方接口','official_status':'ACCEPTED','delivery_job_id':job_id,
                    'ai_assisted':draft.get('automatic') is True or draft.get('mode')=='远程AI'},account['id'],db=db)
        self.store.log(user,'delivery.'+state.lower(),job_id)
        return self.get(user,job_id)

    def recover(self):
        with self.store.lock,self.store.connect() as db:
            for row in db.execute("SELECT * FROM delivery_jobs WHERE status IN ('CALLING','RESERVED')").fetchall():
                payload=self._decode(row)
                status='UNKNOWN' if row['status']=='CALLING' else 'CANCELLED'
                payload['reasons']=['程序中断，需核对在途结果' if status=='UNKNOWN' else '程序重启取消未调用任务']
                self._update(db,row['id'],status,payload)
                db.execute('UPDATE quota_usage SET status=? WHERE job_id=?',('UNKNOWN' if status=='UNKNOWN' else 'RELEASED',row['id']))

    def privacy_delete_jobs(self,db,draft_id):
        for row in db.execute('SELECT * FROM delivery_jobs WHERE draft_id=?',(draft_id,)).fetchall():
            if row['status'] in ('CALLING','UNKNOWN'):
                # Keep only necessary ambiguous-send receipts; no recipient or message body.
                payload={'name':'原始业务记录已删除','purpose':'service_reply','privacy_deleted':True,
                         'reasons':['为避免重复发送，保留必要的在途状态与额度，须人工核对']}
                self._update(db,row['id'],row['status'],payload)
            else:
                db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=? AND status='RESERVED'",(row['id'],))
                db.execute('DELETE FROM delivery_jobs WHERE id=?',(row['id'],))
            # ACCEPTED/UNKNOWN counters are retained through their platform quota window.

    def cancel(self, account_id, identity, reason, db=None):
        if db is None:
            with self.store.lock, self.store.connect() as transaction:
                return self.cancel(account_id, identity, reason, db=transaction)
        rows = db.execute("SELECT * FROM delivery_jobs WHERE account_id=? AND status IN ('QUEUED','RESERVED')", (account_id,)).fetchall()
        for row in rows:
            if identity:
                try:
                    draft = self.store.get(row['draft_id'], db)
                    conversation = self.store.get(draft['conversation_id'], db)
                    if conversation['identity'] != identity:
                        continue
                except ValueError:
                    pass
            data = self._decode(row)
            data['reasons'] = [reason]
            self._update(db, row['id'], 'CANCELLED', data)
            db.execute("UPDATE quota_usage SET status='RELEASED' WHERE job_id=? AND status='RESERVED'", (row['id'],))

    def reconcile(self,user,job_id,outcome,evidence):
        self.core.owner(user);job=self.get(user,job_id)
        if job['status']!='UNKNOWN':raise ValueError('仅结果未知的调用可以核对；正在调用的请求须等待结果')
        if outcome not in ('ACCEPTED','CONFIRMED_NOT_SENT') or len(str(evidence).strip())<8:
            raise ValueError('请选择实际核对结果并填写至少8字的官方界面或回执证据')
        with self.store.lock,self.store.connect() as db:
            job.update(reconciliation_evidence=evidence,reconciled_by=user['name'],reconciled_at=now())
            self._update(db,job_id,outcome,job)
            db.execute('UPDATE quota_usage SET status=? WHERE job_id=?',('RELEASED' if outcome=='CONFIRMED_NOT_SENT' else 'ACCEPTED',job_id))
        self.store.log(user,'delivery.reconciled',job_id,outcome)
        return self.get(user,job_id)
