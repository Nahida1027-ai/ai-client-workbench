import datetime as dt
import tempfile
import unittest
from app.store import Store,now
from app.service import Service


class ContractAdapter:
    def is_verified(self,a):return True
    def check_window(self,a,c,p):return []
    def quota_rules(self,a,c,p):return [{'bucket':'synthetic-window','limit':20}]
    def send(self,a,c,d,j):return {'status':'ACCEPTED','message_id':'synthetic'}


class AutoCareTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.user=self.svc.create_user({'name':'owner','password':'autocare-test-password'})
        self.account=self.svc.save(self.user,'account',{'name':'测试账号','platform':'抖音','business_line':'软件'})
        self.future=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=20)).isoformat(timespec='seconds')
        self.faq=self.svc.save(self.user,'faq',{'account_id':self.account['id'],'question':'软件如何安装？',
           'answer':'请从企业官网下载软件安装包。','category':'使用方法','source':'企业已审核手册','business_line':'软件','valid_until':self.future})
        self.faq=self.svc.action(self.user,'publish',self.faq['id'])
    def tearDown(self):self.tmp.cleanup()
    def conv(self,question='软件如何安装？',official=False):
        conv=self.svc.save(self.user,'conversation',{'account_id':self.account['id'],'identity':'test-recipient','name':'合成测试',
             'question':question,'basis':'人工合成测试'})
        if official:
            conv.update(origin='官方接口',last_inbound_id='synthetic-'+conv['id'])
            conv=self.store.put('conversation',conv,conv['account_id'],conv['id'],conv['version'])
        return conv
    def qualify_fixture(self):
        # Contract fixtures only: do not represent a real 7-day deployment or real platform authorization.
        account=self.store.get(self.account['id']);account.update(status='已授权',expires_at=self.future,application_id='fixture-app')
        self.store.put('account',account,'',account['id'],account['version'])
        self.store.setting('policy',{'paused':False,'daily_send_budget':20});self.svc.delivery.adapters['抖音']=ContractAdapter()
        old=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=8)).isoformat(timespec='seconds')
        for i in range(100):
            row=self.store.put('auto_eval',{'conversation_id':f'fixture-{i}','review':'通过','official_source':True,
                     'faq_id':self.faq['id'],'faq_version':self.faq['version']},self.account['id'])
            if i==0:
                with self.store.connect() as db:db.execute('UPDATE records SET created_at=? WHERE id=?',(old,row['id']))
    def test_manual_shadow_samples_do_not_enable_automatic_mode(self):
        self.svc.autocare.set_mode(self.user,self.account['id'],'影子')
        result=self.svc.autocare.evaluate(self.user,self.conv()['id'])
        self.assertEqual(result['decision'],'建议答复');self.assertFalse(result['official_source'])
        self.svc.autocare.review(self.user,result['id'],'通过','人工核实准确，但属于人工试跑记录')
        check=self.svc.autocare.readiness(self.user,self.account['id'])
        self.assertEqual(check['official_passed_conversations'],0);self.assertEqual(check['manual_samples'],1)
        with self.assertRaisesRegex(ValueError,'不能启用'):self.svc.autocare.set_mode(self.user,self.account['id'],'自动')
    def test_unknown_question_and_risky_request_transfer_to_human(self):
        result=self.svc.autocare.evaluate(self.user,self.conv('我需要定制新功能')['id'])
        self.assertEqual(result['decision'],'转人工')
        conv=self.conv('我要退款并投诉')
        result=self.svc.autocare.evaluate(self.user,conv['id'])
        self.assertEqual(result['decision'],'转人工');self.assertEqual(self.store.get(conv['id'])['mode'],'人工接管')
    def test_explicit_refusal_creates_suppression(self):
        conv=self.conv('不要联系，退订')
        self.svc.autocare.evaluate(self.user,conv['id'])
        self.assertEqual(self.svc.list(self.user,'suppression')[0]['identity'],'test-recipient')
    def test_each_evaluation_is_idempotent(self):
        conv=self.conv();a=self.svc.autocare.evaluate(self.user,conv['id']);b=self.svc.autocare.evaluate(self.user,conv['id'])
        self.assertEqual(a['id'],b['id'])
    def test_deleting_faq_also_removes_derived_shadow_records_and_drafts(self):
        conv=self.conv();self.svc.autocare.evaluate(self.user,conv['id']);self.svc.create_draft(self.user,conv)
        self.assertTrue(self.svc.list(self.user,'auto_eval'));self.assertTrue(self.svc.list(self.user,'draft'))
        self.svc.action(self.user,'delete',self.faq['id'])
        self.assertEqual(self.svc.list(self.user,'auto_eval'),[]);self.assertEqual(self.svc.list(self.user,'draft'),[])
        self.assertEqual(self.store.get(conv['id'])['kind'],'conversation')
    def test_qualified_automatic_reply_still_uses_permission_and_delivery_gateway(self):
        self.qualify_fixture();self.svc.autocare.set_mode(self.user,self.account['id'],'自动')
        conv=self.conv(official=True);conv=self.svc.autocare.enable_conversation(self.user,conv['id'])
        self.store.put('permission',{'identity':'test-recipient','purpose':'service_reply','origin':'official','verified':True,
                 'status':'有效','application_id':'fixture-app','expires_at':self.future},self.account['id'])
        self.svc.autocare.evaluate(self.user,conv['id'])
        drafts=self.svc.list(self.user,'draft');self.assertEqual(len(drafts),1);self.assertTrue(drafts[0]['automatic'])
        jobs=self.svc.delivery.list(self.user);self.assertEqual(jobs[0]['status'],'QUEUED')
        self.assertEqual(self.svc.delivery.dispatch(self.user,jobs[0]['id'])['status'],'ACCEPTED')
    def test_changing_mode_cancels_pending_automatic_jobs(self):
        self.qualify_fixture();self.svc.autocare.set_mode(self.user,self.account['id'],'自动')
        conv=self.conv(official=True);self.svc.autocare.enable_conversation(self.user,conv['id'])
        self.store.put('permission',{'identity':'test-recipient','purpose':'service_reply','origin':'official','verified':True,
                 'status':'有效','application_id':'fixture-app','expires_at':self.future},self.account['id'])
        self.svc.autocare.evaluate(self.user,conv['id'])
        self.svc.autocare.set_mode(self.user,self.account['id'],'影子')
        self.assertEqual(self.svc.delivery.list(self.user)[0]['status'],'CANCELLED')
    def test_serious_review_disables_automatic_mode(self):
        evaluation=self.svc.autocare.evaluate(self.user,self.conv()['id'])
        self.svc.autocare.review(self.user,evaluation['id'],'严重问题','发现可能错误承诺，需要停止自动化')
        self.assertEqual(self.svc.autocare.config(self.account['id'])['mode'],'辅助')


if __name__=='__main__':unittest.main()
