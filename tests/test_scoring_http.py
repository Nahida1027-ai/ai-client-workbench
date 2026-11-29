import json
import unittest
from app.scoring_rules import presets
from tests import test_mfa_http


class ScoringHTTPTests(unittest.TestCase):
    setUp=test_mfa_http.MFAGatewayTests.setUp
    tearDown=test_mfa_http.MFAGatewayTests.tearDown
    call=test_mfa_http.MFAGatewayTests.call
    setup=test_mfa_http.MFAGatewayTests.setup
    enroll=test_mfa_http.MFAGatewayTests.enroll
    full=test_mfa_http.MFAGatewayTests.full
    code=test_mfa_http.MFAGatewayTests.code
    password='mfa-http-owner-password'
    def initialize(self):
        self.full();self.owner=self.call('/api/me')[1]['user']
        self.a=self.svc.save(self.owner,'account',{'name':'测试甲','platform':'抖音','business_line':'游戏'})
        self.b=self.svc.save(self.owner,'account',{'name':'测试乙','platform':'B站','business_line':'其他'})
    def state(self):return self.call('/api/scoring-policy?account_id='+self.a['id'])
    def payload(self,**kw):return dict({'account_id':self.a['id'],'version':self.state()[1]['version']},**kw)
    def test_partial_sessions_csrf_reauthentication_and_recent_mfa(self):
        self.setup()
        self.assertEqual(self.call('/api/scoring-policy?account_id=anything')[0],403)
        self.assertEqual(self.call('/api/scoring-policy/preview',{})[0],403)
        self.enroll();self.call('/api/mfa/ack',{'saved':True});self.owner=self.call('/api/me')[1]['user']
        self.a=self.svc.save(self.owner,'account',{'name':'甲','platform':'抖音','business_line':'游戏'})
        body=self.payload(config=presets()[1]['config'])
        self.assertEqual(self.call('/api/scoring-policy',body,headers={'X-CSRF':'wrong'})[0],403)
        status,result=self.call('/api/scoring-policy',body);self.assertEqual(status,428);self.assertTrue(result['need_password'])
        self.assertEqual(self.call('/api/scoring-policy',dict(body,reauth_password='wrong'))[0],403)
        self.assertIsNone(self.state()[1]['draft'])
        self.stamp+=301;body['reauth_password']=self.password
        status,result=self.call('/api/scoring-policy',body);self.assertEqual(status,428);self.assertTrue(result['need_code'])
        self.assertIsNone(self.state()[1]['draft'])
        body['mfa_code']=self.code();status,result=self.call('/api/scoring-policy',body);self.assertEqual(status,200,result)
        self.assertIsNone(result['active']);self.assertIsNotNone(result['draft'])
        self.assertEqual(self.call('/api/scoring-policy',body)[0],400)  # The old optimistic version cannot be replayed.
        status,result=self.call('/api/scoring-policy/publish',self.payload(reason='核对已保存业务规则并确认发布',reauth_password=self.password))
        self.assertEqual(status,200,result);self.assertEqual(result['active']['number'],1)
    def test_http_preview_history_and_cross_account_operations(self):
        self.initialize()
        self.assertEqual(self.call('/api/scoring-policy',self.payload(config=presets()[1]['config'],reauth_password=self.password))[0],200)
        status,v1=self.call('/api/scoring-policy/publish',self.payload(reason='已核对账号及本次规则内容',reauth_password=self.password));self.assertEqual(status,200)
        source=self.svc.save(self.owner,'source',{'account_id':self.a['id'],'source_type':'主动咨询记录','content_text':'三角洲护航价格，13812345678',
            'occurred_at':'2026-11-10T12:00:00Z','collection_basis':'完全合成的接口验收样本'})
        lead=self.svc.analyze(self.owner,source['id'])
        op=self.svc.create_user({'name':'operator','password':self.password,'role':'运营','accounts':[self.a['id']]},self.owner)
        self.call('/api/login',{'name':'operator','password':self.password});self.enroll();self.call('/api/mfa/ack',{'saved':True})
        preview={'account_id':self.a['id'],'config':presets()[1]['config'],'source':{'content_text':'护航价格 13812345678','source_type':'主动咨询记录'}}
        status,result=self.call('/api/scoring-policy/preview',preview);self.assertEqual(status,200);self.assertNotIn('13812345678',json.dumps(result))
        self.assertEqual(result['contact_status'],'UNKNOWN')
        self.assertEqual(self.call('/api/scoring-policy/preview',dict(preview,account_id=self.b['id']))[0],403)
        self.assertEqual(self.call('/api/scoring-policy/history?account_id='+self.b['id'])[0],403)
        self.assertEqual(self.call('/api/scoring-policy/publish',self.payload(reason='运营不应该能够发布任何版本',reauth_password=self.password))[0],403)
        self.assertEqual(self.call('/api/scoring-policy/regrade',self.payload(reauth_password=self.password))[0],403)
        status,history=self.call('/api/leads/score-history?lead_id='+lead['id']+'&limit=1');self.assertEqual(status,200)
        self.assertEqual(history['items'][0]['rule_revision'],v1['active']['revision']);self.assertNotIn('13812345678',json.dumps(history))
        self.assertEqual(self.call('/api/scoring-policy/history?account_id='+self.a['id']+'&limit=0')[0],400)
        self.assertEqual(self.call('/api/leads/score-history?lead_id='+lead['id']+'&before=garbage')[0],400)
        with self.svc.store.connect() as db:db.execute("UPDATE users SET role='客服' WHERE id=?",(op['id'],))
        self.assertEqual(self.state()[0],403);self.assertEqual(self.call('/api/leads/score-history?lead_id='+lead['id'])[0],403)
    def test_account_cleanup_removes_policy_and_history_even_after_old_backup_restore(self):
        self.initialize()
        self.call('/api/scoring-policy',self.payload(config=presets()[1]['config'],reauth_password=self.password))
        self.call('/api/scoring-policy/publish',self.payload(reason='用于验证整个账号清理及备份重放',reauth_password=self.password))
        status, state = self.call('/api/scoring-policy/regrade', self.payload(reauth_password=self.password))
        self.assertEqual(status, 200, state)
        self.assertEqual(state['regrade']['status'], 'queued')
        source=self.svc.save(self.owner,'source',{'account_id':self.a['id'],'source_type':'主动咨询记录','content_text':'三角洲护航多少钱',
            'collection_basis':'完全合成的删除流程验收样本'})
        self.svc.analyze(self.owner,source['id']);backup=self.svc.store.backup()
        status,result=self.call('/api/cleanup-account',{'id':self.a['id'],'password':self.password});self.assertEqual(status,200,result)
        self.svc.backups.restore(self.owner,backup,self.password)
        with self.svc.store.connect() as db:
            for table in ('score_profiles','score_revisions','score_evaluations','score_regrade_jobs'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table+' WHERE account_id=?',(self.a['id'],)).fetchone()[0],0)
        self.assertEqual(self.svc.store.get(self.b['id'])['name'],'测试乙')


if __name__=='__main__':unittest.main()
