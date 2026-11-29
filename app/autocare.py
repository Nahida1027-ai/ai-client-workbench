"""Auditable exact-FAQ automation with shadow evaluation and strict release gates."""
import datetime as dt
import re
from .store import now,uid


def canonical(text):return re.sub(r'[\s，。？！,.!?：:；;]+','',str(text)).casefold()
RISK=re.compile('退款|投诉|合同|验证码|密码|银行卡|身份证|真人|转人工|未成年|收益|保本|法律意见|诊断|用药|借贷|投资|支付|不要联系|退订|价格|报价|优惠|[￥$]|[0-9]+元')


class AutoCare:
    def __init__(self,core):self.core=core;self.store=core.store
    def config(self,account_id):
        return self.store.setting('auto_customer:'+account_id) or {'mode':'辅助','version':'initial'}
    def faqs(self,user,account_id):
        account=self.core.check_account(user,account_id)
        return [f for f in self.store.list('faq',[account_id]) if f['account_id']==account_id and f.get('status')=='已发布'
                and f.get('valid_until','')>now() and f.get('business_line')==account.get('business_line')]
    def readiness(self,user,account_id):
        account=self.core.check_account(user,account_id);faqs=self.faqs(user,account_id);reasons=[]
        adapter=self.core.delivery.adapter(account)
        if not adapter or not adapter.is_verified(account):reasons.append('缺少已验收的官方消息发送适配器')
        if account.get('status')!='已授权' or account.get('expires_at','')<=now():reasons.append('官方账号授权无效')
        if self.store.setting('policy').get('paused',True):reasons.append('全局外发暂停')
        if not faqs:reasons.append('没有已发布且适用的标准问答')
        if len({canonical(f['question']) for f in faqs})!=len(faqs):reasons.append('标准问答存在重复问题，需要先明确唯一答案')
        if any(RISK.search(f['question']+' '+f['answer']) for f in faqs):reasons.append('标准问答包含需转人工的高风险或报价内容')
        versions={f['id']:f['version'] for f in faqs}
        samples=[e for e in self.store.list('auto_eval',[account_id]) if e.get('official_source') is True
                 and e.get('review')=='通过' and versions.get(e.get('faq_id'))==e.get('faq_version')]
        unique={e['conversation_id']:e for e in samples}
        if len(unique)<100:reasons.append(f'官方来源影子运行通过样本不足100个独立会话（当前{len(unique)}）')
        seven_days=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=7)).isoformat(timespec='seconds')
        if not samples or min(e['created_at'] for e in samples)>seven_days:reasons.append('尚未完成至少7天影子运行')
        for faq in faqs:
            if sum(e.get('faq_id')==faq['id'] for e in unique.values())<3:reasons.append('部分标准问答缺少至少3个独立官方会话的通过样本');break
        serious=[e for e in self.store.list('auto_eval',[account_id]) if e.get('review')=='严重问题' and e.get('created_at','')>=seven_days]
        if serious:reasons.append('最近7天存在严重问题，必须保持人工处理')
        return {'allowed':not reasons,'reasons':list(dict.fromkeys(reasons)),'official_passed_conversations':len(unique),
                'manual_samples':sum(not e.get('official_source') for e in self.store.list('auto_eval',[account_id])),'faq_count':len(faqs)}

    def set_mode(self,user,account_id,mode):
        self.core.owner(user);self.core.check_account(user,account_id)
        if mode not in ('辅助','影子','自动'):raise ValueError('自动客服模式无效')
        if mode=='自动':
            check=self.readiness(user,account_id)
            if not check['allowed']:raise ValueError('不能启用自动客服：'+'；'.join(check['reasons']))
        cfg={'mode':mode,'version':uid(),'updated_by':user['name'],'updated_at':now()}
        self.store.setting('auto_customer:'+account_id,cfg)
        if mode!='自动':self.core.delivery.cancel(account_id,None,'自动客服模式已改变，请重新审核待发消息')
        self.store.log(user,'autocare.mode_changed',account_id,mode)
        return cfg

    def enable_conversation(self,user,conversation_id):
        self.core.owner(user);conv=self.core.get(user,conversation_id)
        if conv['kind']!='conversation' or conv.get('origin')!='官方接口' or not conv.get('last_inbound_id'):
            raise ValueError('只有真实官方入站会话可以启用自动回复')
        check=self.readiness(user,conv['account_id'])
        if not check['allowed'] or self.config(conv['account_id'])['mode']!='自动':raise ValueError('账号自动客服未通过准入或尚未启用')
        conv.update(mode='自动',control_version=conv['control_version']+1)
        saved=self.store.put('conversation',conv,conv['account_id'],conv['id'],conv['version'])
        self.core.delivery.cancel(conv['account_id'],conv['identity'],'会话控制模式已改变')
        self.store.log(user,'conversation.automatic_enabled',conv['id'])
        return saved

    def evaluate(self,user,conversation_id):
        with self.store.lock:return self._evaluate_checked(user,conversation_id)

    def _evaluate_checked(self,user,conversation_id):
        if not self.core.systems.is_actor(user):user=self.core.current_user(user['id'])
        if self.core.systems.is_actor(user):
            with self.store.lock:
                self.core.systems.require(user,'conversation.evaluate')
                return self._evaluate(user,conversation_id)
        return self._evaluate(user,conversation_id)

    def _evaluate(self,user,conversation_id):
        if self.core.systems.is_actor(user):self.core.systems.require(user,'conversation.evaluate')
        else:self.core.writable(user,'conversation')
        conv=self.core.get(user,conversation_id)
        if conv['kind']!='conversation':raise ValueError('请选择客服会话')
        cfg=self.config(conv['account_id']);faq=None;decision='转人工';reasons=[]
        with self.store.connect() as db:
            effect_key=self.core.events.effect_key(user,conversation_id,db)
            effect=db.execute('SELECT record_id FROM dedup WHERE key=?',(effect_key,)).fetchone() if effect_key else None
            cached=self.store.get(effect[0],db) if effect else None
        if cached:
            self._resume_automatic(user,conv,cached,cfg)
            return cached
        if re.search('不要联系|退订|别再联系',conv['question']):
            existing=any(s['identity']==conv['identity'] for s in self.core.list(user,'suppression') if s['account_id']==conv['account_id'])
            if not existing:self.core.save(user,'suppression',{'account_id':conv['account_id'],'identity':conv['identity'],
                          'scope':'此账号所有用途','reason':'用户咨询明确表示拒绝联系，已自动停止触达'})
        if conv.get('mode')=='人工接管':reasons.append('已由人工接管')
        if RISK.search(conv['question']):
            reasons.append('咨询涉及高风险或明确要求人工/拒绝联系')
            if conv.get('mode')!='人工接管':
                conv.update(mode='人工接管',control_version=conv['control_version']+1)
                conv=self.store.put('conversation',conv,conv['account_id'],conv['id'],conv['version'])
                self.core.delivery.cancel(conv['account_id'],conv['identity'],'咨询需要人工处理')
        matching=[f for f in self.faqs(user,conv['account_id']) if canonical(f['question'])==canonical(conv['question'])]
        if len(matching)==1:
            faq=matching[0]
            if RISK.search(faq['answer']):reasons.append('标准答案包含必须人工处理的内容')
        else:reasons.append('未匹配唯一的已审核标准问答')
        if not reasons and faq:decision='建议答复'
        official=conv.get('origin')=='官方接口' and bool(conv.get('last_inbound_id'))
        key='auto-eval:'+conv['id']+':'+str(conv['version'])+':'+cfg['version']
        with self.store.lock,self.store.connect() as db:
            hit=db.execute('SELECT record_id FROM dedup WHERE key=?',(key,)).fetchone()
            result=self.store.get(hit[0],db) if hit else self.store.put('auto_eval',{'name':conv['name'],'conversation_id':conv['id'],'decision':decision,
                 'reasons':reasons,'suggested_answer':faq['answer'] if faq and not reasons else '',
                 'faq_id':faq['id'] if faq else '', 'faq_version':faq['version'] if faq else 0,
                 'official_source':official,'source_note':'官方入站消息' if official else '人工记录，仅作试跑，不计入自动准入样本',
                 'trigger_inbound_id':conv.get('last_inbound_id',''),'mode':cfg['mode'],'config_version':cfg['version'],'review':'待复核'},conv['account_id'],db=db)
            if not hit:db.execute('INSERT INTO dedup VALUES (?,?)',(key,result['id']))
            if effect_key:db.execute('INSERT OR REPLACE INTO dedup VALUES (?,?)',(effect_key,result['id']))
        self._resume_automatic(user,conv,result,cfg)
        self.store.log(user,'autocare.evaluated',result['id'],decision)
        return result

    def _resume_automatic(self,user,conv,evaluation,cfg):
        if cfg['mode']!='自动' or evaluation.get('decision')!='建议答复' or not evaluation.get('official_source'):return
        if evaluation.get('config_version')!=cfg['version'] or evaluation.get('trigger_inbound_id')!=conv.get('last_inbound_id'):raise ValueError('客服配置或入站消息已改变，请人工核对')
        faq=self.core.get(user,evaluation['faq_id'])
        if faq['version']!=evaluation['faq_version'] or faq.get('status')!='已发布' or faq.get('valid_until','')<=now():raise ValueError('原评测引用的标准问答已改变或失效')
        self._queue_automatic(user,conv,faq,evaluation,cfg)

    def review(self,user,evaluation_id,verdict,reason):
        with self.store.lock:return self._review(user,evaluation_id,verdict,reason)

    def _review(self,user,evaluation_id,verdict,reason):
        if not self.core.systems.is_actor(user):user=self.core.current_user(user['id'])
        self.core.writable(user,'conversation');record=self.core.get(user,evaluation_id)
        if record['kind']!='auto_eval' or verdict not in ('通过','不通过','严重问题') or not str(reason).strip():
            raise ValueError('请选择评测结果并填写复核意见')
        record.update(review=verdict,review_reason=reason,reviewed_by=user['name'],reviewed_at=now())
        saved=self.store.put('auto_eval',record,record['account_id'],record['id'],record['version'])
        if verdict=='严重问题':
            self.store.setting('auto_customer:'+record['account_id'],{'mode':'辅助','version':uid(),'reason':'出现严重问题，自动停止'})
            self.core.delivery.cancel(record['account_id'],None,'自动客服评测发现严重问题')
        self.store.log(user,'autocare.reviewed',record['id'],verdict)
        return saved

    def _queue_automatic(self,user,conv,faq,evaluation,config):
        if conv.get('mode')!='自动':return
        if not self.readiness(user,conv['account_id'])['allowed']:return
        with self.store.lock,self.store.connect() as db:
            key='auto-draft:'+conv['id']+':'+conv['last_inbound_id']
            hit=db.execute('SELECT record_id FROM dedup WHERE key=?',(key,)).fetchone()
            if hit:draft=self.store.get(hit[0],db)
            else:
                automatic=[]
                for row in db.execute("SELECT * FROM records WHERE kind='draft' AND account_id=?",(conv['account_id'],)):
                    item=self.store._decode(row)
                    if item.get('conversation_id')==conv['id'] and item.get('automatic'):automatic.append(item)
                matching=[item for item in automatic if item.get('trigger_inbound_id')==conv['last_inbound_id']]
                if len(matching)>1:raise ValueError('存在多条旧待发草稿，请人工核对发送队列')
                if matching:draft=matching[0]
                else:
                    if len(automatic)>=3:return
                    draft=self.store.put('draft',{'name':conv['name'],'conversation_id':conv['id'],'text':faq['answer'],
              'knowledge_refs':[{'id':faq['id'],'version':faq['version'],'title':faq['question'],'quote':faq['answer'],'part':1}],
              'control_version':conv['control_version'],'status':'自动校验通过','mode':'标准问答自动校验','requires_human':False,
              'automatic':True,'auto_config_version':config['version'],'auto_eval_id':evaluation['id'],
                      'trigger_inbound_id':conv['last_inbound_id']},conv['account_id'],db=db)
                db.execute('INSERT INTO dedup VALUES (?,?)',(key,draft['id']))
        self.core.delivery.request(user,draft['id'],'auto:'+conv['id']+':'+conv['last_inbound_id'])

    def validate_automatic(self,user,draft):
        conv=self.core.get(user,draft['conversation_id']);cfg=self.config(draft['account_id']);reasons=[]
        if cfg['mode']!='自动' or cfg['version']!=draft.get('auto_config_version'):reasons.append('自动客服配置已改变或未启用')
        if conv.get('mode')!='自动':reasons.append('此会话未允许自动客服')
        if conv.get('origin')!='官方接口' or not conv.get('last_inbound_id') or conv.get('last_inbound_id')!=draft.get('trigger_inbound_id'):
            reasons.append('自动回复不对应当前有效的官方入站消息')
        refs=draft.get('knowledge_refs',[])
        faq=next((f for f in self.faqs(user,draft['account_id']) if len(refs)==1 and f['id']==refs[0]['id'] and f['version']==refs[0]['version']),None)
        if not faq or draft.get('text')!=faq['answer'] or RISK.search(conv['question']+' '+draft.get('text','')):
            reasons.append('自动回复未通过标准问答与风险校验')
        if not self.readiness(user,draft['account_id'])['allowed']:reasons.append('自动客服准入条件不满足')
        return reasons
