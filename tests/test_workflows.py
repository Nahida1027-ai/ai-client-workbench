import datetime as dt
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from app.store import Store,now
from app.service import Service
from app.analysis import score_source
from app.security import protect,unprotect,password_hash,password_verify


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'test-password-123'})
        self.a=self.svc.save(self.owner,'account',{'name':'账号一','platform':'抖音','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'账号二','platform':'B站','business_line':'其他'})
        self.store.setting('business',{'name':'软件','keywords':['软件'],'exclude_words':['招聘'],'service_area':'上海'})

    def tearDown(self):self.tmp.cleanup()

    def source(self,**kw):
        data={'account_id':self.a['id'],'author_name':'测试客户','author_id':'oid-test',
              'source_type':'主动咨询记录','content_text':'我在上海，想购买软件，具体安装环境和交付方案请报价。',
              'occurred_at':now(),'collection_basis':'测试用户授权的本地测试记录'}
        data.update(kw)
        return self.svc.save(self.owner,'source',data)

    def conv(self,**kw):
        data={'account_id':self.a['id'],'identity':'oid-test','name':'测试客户','question':'软件如何安装？','basis':'测试记录'}
        data.update(kw)
        return self.svc.save(self.owner,'conversation',data)

    def knowledge(self,**kw):
        data={'account_id':self.a['id'],'title':'安装说明','business_line':'软件','content':'软件安装需先下载官方安装包。',
              'source':'经过审核的企业手册','keywords':'软件,安装','valid_until':(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=10)).isoformat()}
        data.update(kw)
        return self.svc.save(self.owner,'knowledge',data)

    def test_dpapi_and_password(self):
        encrypted=protect('private-客户');self.assertNotIn('private',encrypted)
        self.assertEqual(unprotect(encrypted),'private-客户')
        encoded=password_hash('test-password-123');self.assertTrue(password_verify('test-password-123',encoded))
        self.assertFalse(password_verify('wrong-password',encoded))

    def test_encrypted_payload_at_rest(self):
        self.source(content_text='UNIQUE_PRIVATE_CUSTOMER_TEXT')
        with self.store.connect() as db:
            payload=db.execute("SELECT payload FROM records WHERE kind='source'").fetchone()[0]
        self.assertNotIn('UNIQUE_PRIVATE_CUSTOMER_TEXT',payload)
        self.assertNotIn(b'UNIQUE_PRIVATE_CUSTOMER_TEXT',Path(self.store.path).read_bytes())

    def test_source_dedup_and_one_lead(self):
        src=self.source();src2=self.source(external_id='',occurred_at=src['occurred_at'])
        self.assertEqual(src['id'],src2['id'])
        one=self.svc.analyze(self.owner,src['id']);two=self.svc.analyze(self.owner,src['id'])
        self.assertEqual(one['id'],two['id']);self.assertEqual(len(self.svc.list(self.owner,'lead')),1)

    def test_reanalysis_preserves_review_and_crm(self):
        src=self.source();lead=self.svc.analyze(self.owner,src['id'])
        self.svc.action(self.owner,'review',lead['id'],{'status':'已确认','reason':'核实需求'})
        customer=self.svc.action(self.owner,'to_customer',lead['id'])
        again=self.svc.analyze(self.owner,src['id'])
        self.assertEqual(again['status'],'已确认');self.assertEqual(again['customer_id'],customer['id'])
        self.assertEqual(self.svc.action(self.owner,'to_customer',lead['id'])['id'],customer['id'])

    def test_account_acl_on_reads_writes_actions(self):
        user=self.svc.create_user({'name':'operator','password':'test-password-123','role':'运营','accounts':[self.a['id']]},self.owner)
        src=self.source(account_id=self.b['id']);self.assertEqual(self.svc.list(user,'source'),[])
        for action in (lambda:self.svc.get(user,src['id']),lambda:self.svc.analyze(user,src['id']),lambda:self.svc.save(user,'source',dict(src,account_id=self.b['id']))):
            with self.assertRaises(PermissionError):action()

    def test_readonly_and_special_roles(self):
        auditor=self.svc.create_user({'name':'auditor','password':'test-password-123','role':'审计只读','accounts':[self.a['id']]},self.owner)
        src=self.source()
        with self.assertRaises(PermissionError):self.svc.action(auditor,'analyze',src['id'])
        with self.assertRaises(PermissionError):self.svc.save(auditor,'customer',{})
        visible=self.svc.list(auditor,'source')[0]
        self.assertNotIn('content_text',visible)
        self.assertNotIn('author_id',self.svc.get(auditor,src['id']))

    def test_high_score_does_not_grant_contact(self):
        lead=self.svc.analyze(self.owner,self.source()['id'])
        self.assertGreaterEqual(lead['score'],75);self.assertEqual(lead['contact_status'],'UNKNOWN')
        draft=self.svc.create_draft(self.owner,self.conv())
        with self.assertRaisesRegex(ValueError,'发送被阻断'):self.svc.action(self.owner,'send',draft['id'])

    def test_negation_unknown_time_and_noise(self):
        src=self.source(content_text='我不需要购买软件，不要联系',occurred_at='')
        result=score_source(src,self.store.setting('business'))
        self.assertEqual(result['score'],0);self.assertEqual(result['components']['T'],0)
        self.assertTrue(result['negative'])

    def test_knowledge_publish_and_isolation(self):
        doc=self.knowledge();conv=self.conv()
        draft=self.svc.create_draft(self.owner,conv);self.assertEqual(draft['knowledge_refs'],[])
        published=self.svc.action(self.owner,'publish',doc['id'])
        draft=self.svc.create_draft(self.owner,conv);self.assertEqual(draft['knowledge_refs'][0]['id'],doc['id'])
        other=self.knowledge(account_id=self.b['id'],content='软件安装机密账号二')
        self.svc.action(self.owner,'publish',other['id'])
        draft=self.svc.create_draft(self.owner,conv);self.assertNotIn('机密账号二',draft['text'])
        edited=self.svc.save(self.owner,'knowledge',published,published['id'],published['version'])
        self.assertEqual(edited['status'],'草稿')
        self.assertEqual(self.svc.create_draft(self.owner,conv)['knowledge_refs'],[])

    def test_expired_knowledge_not_publishable(self):
        doc=self.knowledge(valid_until='2020-01-01T00:00:00Z')
        with self.assertRaisesRegex(ValueError,'已过期'):self.svc.action(self.owner,'publish',doc['id'])

    def test_takeover_invalidates_old_draft_and_suppression(self):
        conv=self.conv();draft=self.svc.create_draft(self.owner,conv)
        self.svc.action(self.owner,'takeover',conv['id'])
        self.svc.save(self.owner,'suppression',{'account_id':self.a['id'],'identity':'oid-test','scope':'此账号所有用途','reason':'用户拒绝'})
        reasons=self.svc.delivery_reasons(self.owner,draft)
        self.assertIn('会话已人工接管',reasons);self.assertIn('会话控制版本已改变',reasons);self.assertIn('接收方已禁止联系',reasons)

    def test_rules_idempotent_internal_only(self):
        rule=self.svc.save(self.owner,'rule',{'account_id':self.a['id'],'title':'高意向复核','trigger':'确认任意线索',
                  'action':'创建跟进任务','owner':'owner','due_minutes':30})
        self.svc.action(self.owner,'toggle_rule',rule['id'])
        lead=self.svc.analyze(self.owner,self.source()['id'])
        for _ in range(2):self.svc.action(self.owner,'review',lead['id'],{'status':'已确认','reason':'真实需求'})
        self.assertEqual(len(self.svc.list(self.owner,'task')),1)

    def test_csv_validation_preview_import_dedup(self):
        text='author_name,content_text,occurred_at\n客户一,软件多少钱,\n客户二,,bad\n'
        preview=self.svc.import_csv(self.owner,text,self.a['id'],'合法测试记录')
        self.assertEqual(preview['valid'],1);self.assertEqual(self.svc.list(self.owner,'source'),[])
        for _ in range(2):self.svc.import_csv(self.owner,text,self.a['id'],'合法测试记录',True)
        self.assertEqual(len(self.svc.list(self.owner,'source')),1)

    def test_evidence_from_model_must_exist(self):
        src=self.source()
        with patch('app.analysis.model_call',return_value={'summary':'虚构','evidence_quote':'NOT IN SOURCE'}):
            with self.assertRaisesRegex(ValueError,'引用无法定位'):self.svc.analyze(self.owner,src['id'],True)
        self.assertEqual(self.svc.list(self.owner,'lead'),[])

    def test_optimistic_concurrency(self):
        self.svc.save(self.owner,'account',self.a,self.a['id'],self.a['version'])
        with self.assertRaisesRegex(ValueError,'已被修改'):self.svc.save(self.owner,'account',self.a,self.a['id'],self.a['version'])

    def test_delete_source_cascades_and_backup_integrity(self):
        src=self.source();lead=self.svc.analyze(self.owner,src['id'])
        self.svc.action(self.owner,'review',lead['id'],{'status':'已确认','reason':'验证'})
        self.svc.action(self.owner,'to_customer',lead['id'])
        filename=self.store.backup()
        with closing(sqlite3.connect(self.store.directory/'backups'/filename)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        self.svc.action(self.owner,'delete',src['id'])
        self.assertEqual(self.svc.list(self.owner,'lead'),[]);self.assertEqual(self.svc.list(self.owner,'customer'),[])

    def test_oauth_state_and_redirect_are_validated(self):
        start=self.svc.oauth_start(self.owner,self.a['id'],{'client_key':'example','client_secret':'NOT_REAL','scope':'user_info','redirect_uri':'https://example.com/cb'})
        self.assertTrue(start['url'].startswith('https://open.douyin.com/'))
        with patch('app.service.remote_json') as remote:
            with self.assertRaisesRegex(ValueError,'不匹配'):self.svc.oauth_finish(self.owner,self.a['id'],{'callback_url':'https://evil.invalid/cb?code=x&state=y'})
            remote.assert_not_called()

    def test_settings_cannot_enable_unimplemented_sender(self):
        self.svc.settings(self.owner,{'policy':{'paused':False,'raw_retention_days':30,'audit_retention_days':180}})
        self.assertTrue(self.store.setting('policy')['paused'])

    def test_retention_preserves_confirmed_but_removes_expired_unreviewed(self):
        old=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=40)).isoformat(timespec='seconds')
        expired=self.source(content_text='旧的未确认软件需求')
        kept=self.source(content_text='旧的已确认软件需求')
        for record in (expired,kept):
            record['collected_at']=old
            self.store.put('source',record,record['account_id'],record['id'],record['version'])
        lead=self.svc.analyze(self.owner,kept['id'])
        self.svc.action(self.owner,'review',lead['id'],{'status':'已确认','reason':'仍有有效需求'})
        result=self.svc.retention_cleanup()
        self.assertGreater(result['removed'],0)
        self.assertEqual([r['id'] for r in self.svc.list(self.owner,'source')],[kept['id']])


if __name__=='__main__':unittest.main()
