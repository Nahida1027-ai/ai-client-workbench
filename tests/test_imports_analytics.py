import datetime as dt
import json
import tempfile
import unittest
from unittest.mock import patch
from app.store import Store,now
from app.service import Service
from app.imports import parse_csv
from app.security import unprotect


class ImportAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'test-password-123'})
        self.a=self.svc.save(self.owner,'account',{'name':'甲账号','platform':'B站','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'乙账号','platform':'抖音','business_line':'其他'})
    def tearDown(self):self.tmp.cleanup()
    def preview(self,text='编号,原文\na,想咨询软件\nb,如何安装\n',**values):
        return self.svc.imports.preview(self.owner,{'account_id':self.a['id'],'basis':'已授权官方导出测试文件',
            'text':text,'mapping':{'external_id':'编号','content_text':'原文'},**values})
    def job(self):
        job=self.preview();self.svc.imports.commit(self.owner,job['id'],job['version']);return job
    def test_mapping_background_progress_and_duplicate_summary(self):
        job=self.preview('编号,原文\na,想咨询软件\nb,如何安装\na,想咨询软件\nc,\n')
        self.assertEqual((job['total'],job['valid'],job['errors_count']),(4,3,1))
        self.assertEqual(self.svc.list(self.owner,'source'),[])
        self.svc.imports.commit(self.owner,job['id'],job['version']);self.svc.imports.process(1)
        self.assertEqual(self.svc.imports.get(self.owner,job['id'])['progress'],1)
        self.svc.imports.process(20);result=self.svc.imports.get(self.owner,job['id'])
        self.assertEqual((result['status'],result['accepted'],result['created'],result['duplicates']),('COMPLETED',3,2,1))
        self.assertIn('原文内容为空',self.svc.imports.errors_csv(self.owner,job['id']))
        with self.store.connect() as db:
            row=db.execute('SELECT file,options,summary FROM import_jobs WHERE id=?',(job['id'],)).fetchone()
        self.assertEqual(row['file'],'');self.assertEqual(row['options'],'');self.assertEqual(json.loads(unprotect(row['summary']))['preview'],[])
        with self.store.connect() as db:self.assertIsNone(db.execute('SELECT 1 FROM import_payloads WHERE job_id=?',(job['id'],)).fetchone())
        self.svc.imports.process();self.assertEqual(len(self.svc.list(self.owner,'import_batch')),1)
    def test_interrupted_row_rolls_back_source_audit_index_and_checkpoint(self):
        job=self.job();original=self.svc.save
        def crash(*args,**kwargs):
            result=original(*args,**kwargs);raise RuntimeError('simulated power interruption')
        with patch.object(self.svc,'save',side_effect=crash):
            with self.assertRaises(RuntimeError):self.svc.imports.process(1)
        self.assertEqual(len(self.svc.list(self.owner,'source')),0)
        self.svc.imports.recover();self.svc.imports.process(10);result=self.svc.imports.get(self.owner,job['id'])
        self.assertEqual((result['accepted'],result['created'],result['duplicates']),(2,2,0))
        self.assertEqual(len(self.svc.list(self.owner,'source')),2)
    def test_replays_previously_committed_row_from_older_importer_without_double_count(self):
        job=self.job()
        self.svc.save(self.owner,'source',{'account_id':self.a['id'],'external_id':'a','content_text':'想咨询软件','source_type':'官方导出','collection_basis':'已授权官方导出测试文件'},provenance={'job_id':job['id'],'row':2})
        self.svc.imports.process(10);result=self.svc.imports.get(self.owner,job['id'])
        self.assertEqual((result['accepted'],result['created'],result['duplicates']),(2,2,0))
        self.assertEqual(len(self.svc.list(self.owner,'source')),2)
    def test_checkpoint_failure_also_rolls_back_after_inner_savepoint_released(self):
        import sqlite3
        job=self.job()
        with self.store.connect() as db:
            db.execute("CREATE TRIGGER interrupt_checkpoint BEFORE UPDATE ON import_jobs WHEN NEW.cursor>OLD.cursor BEGIN SELECT RAISE(ABORT,'simulated checkpoint interruption'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.svc.imports.process(1)
        self.assertEqual(self.svc.list(self.owner,'source'),[])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='source.saved'").fetchone()[0],0)
            db.execute('DROP TRIGGER interrupt_checkpoint')
        self.svc.imports.recover();self.svc.imports.process(10)
        self.assertEqual(self.svc.imports.get(self.owner,job['id'])['created'],2)
    def test_revoked_import_owner_pauses_and_new_authorized_owner_resumes(self):
        operator=self.svc.create_user({'name':'operator','password':'test-password-123','role':'运营','accounts':[self.a['id']]},self.owner)
        job=self.preview();self.svc.imports.commit(operator,job['id'],job['version'])
        with self.store.connect() as db:db.execute('UPDATE users SET accounts=? WHERE id=?',('[]',operator['id']))
        self.svc.imports.process();self.assertEqual(self.svc.imports.get(self.owner,job['id'])['status'],'PAUSED')
        self.assertEqual(self.svc.list(self.owner,'source'),[])
        self.svc.imports.control(self.owner,job['id'],'resume');self.svc.imports.process(10)
        self.assertEqual(self.svc.imports.get(self.owner,job['id'])['status'],'COMPLETED')
    def test_privacy_delete_cancels_staged_copy_and_restore_does_not_resume_it(self):
        job=self.job();self.svc.imports.process(1);backup=self.store.backup()
        source=self.svc.list(self.owner,'source')[0];self.svc.delete_record(self.owner,source)
        result=self.svc.imports.get(self.owner,job['id']);self.assertEqual(result['status'],'CANCELLED')
        self.svc.imports.process();self.assertEqual(self.svc.list(self.owner,'source'),[])
        self.svc.backups.restore(self.owner,backup,'test-password-123');self.svc.imports.process()
        self.assertEqual(self.svc.list(self.owner,'source'),[]);self.assertEqual(self.svc.imports.get(self.owner,job['id'])['status'],'CANCELLED')
    def test_csv_rejects_duplicate_headers_overflow_and_cross_account_mapping(self):
        for text in ('内容,内容\na,b','content_text\n','content_text\n"unterminated'):
            with self.assertRaises(ValueError):parse_csv(text)
        with self.assertRaises(ValueError):self.preview(mapping={'content_text':'原文','account_id':'编号'})
        limited=self.svc.create_user({'name':'limited','password':'test-password-123','role':'运营','accounts':[self.b['id']]},self.owner)
        job=self.preview()
        with self.assertRaises(PermissionError):self.svc.imports.get(limited,job['id'])
        self.assertEqual(self.svc.imports.list(limited),[])
    def test_expired_staging_is_removed(self):
        job=self.preview()
        old=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=8)).isoformat()
        with self.store.connect() as db:db.execute('UPDATE import_jobs SET updated_at=? WHERE id=?',(old,job['id']))
        self.svc.imports.expire();self.assertEqual(self.svc.imports.get(self.owner,job['id'])['status'],'CANCELLED')
    def conv(self,inbound=None):
        return self.svc.save(self.owner,'conversation',{'account_id':self.a['id'],'name':'测试客户','identity':'subject',
            'question':'软件如何安装？','basis':'测试授权记录','inbound_at':inbound or ''})
    def test_missing_metrics_are_unknown_and_system_ack_is_not_first_response(self):
        conv=self.conv((dt.datetime.now(dt.timezone.utc)-dt.timedelta(minutes=10)).isoformat())
        self.svc.analytics.add_activity(self.owner,conv['id'],{'type':'系统确认','content':'已收到','occurred_at':now()})
        report=self.svc.analytics.report(self.owner)
        self.assertEqual(report['missing_response'],1);self.assertIsNone(report['first_response']['manual']['median_seconds'])
        self.assertIsNone(report['platform_acceptance_rate']);self.assertIsNone(report['ai_resolution']['rate'])
        self.assertEqual(report['cost_per_confirmed'],{})
        self.svc.analytics.add_activity(self.owner,conv['id'],{'type':'人工服务答复','content':'请下载官方安装包','occurred_at':now()})
        report=self.svc.analytics.report(self.owner);self.assertEqual(report['first_response']['manual']['samples'],1)
        self.assertGreater(report['first_response']['manual']['median_seconds'],590)
        self.assertEqual(self.svc.get(self.owner,conv['id'])['mode'],'人工接管')
    def test_cohorts_mature_and_editing_crm_keeps_original_attribution(self):
        source=self.svc.save(self.owner,'source',{'account_id':self.a['id'],'content_text':'需要软件','collection_basis':'测试依据','source_type':'主动咨询记录'})
        lead=self.svc.analyze(self.owner,source['id']);lead=self.svc.action(self.owner,'review',lead['id'],{'status':'已确认','reason':'核实需求'})
        first=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=10)).isoformat()
        lead['confirmed_at']=first;lead=self.store.put('lead',lead,self.a['id'],lead['id'],lead['version'])
        customer=self.svc.action(self.owner,'to_customer',lead['id'])
        customer=self.svc.save(self.owner,'customer',dict(customer,need='补充安装需求'),customer['id'],customer['version'])
        self.assertEqual(customer['source_lead_id'],lead['id'])
        for code,amount in [('CNY',100),('USD',10)]:
            self.svc.save(self.owner,'deal',{'account_id':self.a['id'],'customer_id':customer['id'],'amount':amount,'currency':code,
                'evidence':'测试成交凭证','occurred_at':(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=5)).isoformat()})
        self.svc.save(self.owner,'cost',{'account_id':self.a['id'],'category':'模型','amount':20,'currency':'CNY','evidence':'实际账单测试','occurred_at':now()})
        report=self.svc.analytics.report(self.owner)
        self.assertEqual(report['cohorts'][0]['mature'],1);self.assertEqual(report['cohorts'][0]['converted'],1)
        self.assertEqual(report['cohorts'][1]['mature'],0);self.assertEqual(report['cohorts'][1]['observing'],1)
        self.assertEqual(report['revenue_by_currency'],{'CNY':100.0,'USD':10.0});self.assertEqual(report['cost_per_confirmed'],{'CNY':20.0})
        self.assertFalse(report['includes_labor'])
        again=self.svc.analyze(self.owner,source['id']);self.assertEqual(again['confirmed_at'],first)
        other=self.svc.create_user({'name':'other','password':'test-password-123','role':'运营','accounts':[self.b['id']]},self.owner)
        self.assertEqual(self.svc.analytics.report(other)['revenue_by_currency'],{})
        with self.assertRaises(PermissionError):self.svc.analytics.report(other,account_id=self.a['id'])
    def test_ai_silence_is_unknown_and_latest_manual_evaluation_is_explicit(self):
        conv=self.conv((dt.datetime.now(dt.timezone.utc)-dt.timedelta(minutes=10)).isoformat())
        draft=self.store.put('draft',{'name':'测试草稿','conversation_id':conv['id'],'text':'测试生成的安装答复','mode':'远程AI'},self.a['id'])
        self.svc.analytics.add_activity(self.owner,conv['id'],{'type':'人工服务答复','content':'实际采用的答复','occurred_at':now(),'draft_id':draft['id']})
        report=self.svc.analytics.report(self.owner)['ai_resolution'];self.assertIsNone(report['rate']);self.assertEqual(report['unknown'],1)
        self.svc.analytics.add_activity(self.owner,conv['id'],{'type':'解决情况评估','content':'已向客户核实问题解决','occurred_at':now(),'resolution':'已解决'})
        report=self.svc.analytics.report(self.owner)['ai_resolution'];self.assertEqual((report['evaluated'],report['solved'],report['rate']),(1,1,100.0))
        self.svc.delete_record(self.owner,conv);self.assertEqual(self.svc.list(self.owner,'activity'),[])
    def test_record_type_confusion_cannot_overwrite_source_as_customer(self):
        job=self.job();self.svc.imports.process(1);source=self.svc.list(self.owner,'source')[0]
        with self.assertRaises(ValueError):self.svc.save(self.owner,'customer',{'account_id':self.a['id'],'name':'伪装客户','need':'尝试换类型','stage':'待跟进','owner':'owner'},source['id'],source['version'])
        self.assertEqual(self.svc.get(self.owner,source['id'])['kind'],'source')
