import datetime as dt
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from app.store import Store,now
from app.service import Service
from app.model_gateway import ModelGateway,normalized
from app.maintenance import MaintenanceGate


class RestoreModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'restore-test-password'})
        self.account=self.svc.save(self.owner,'account',{'name':'账号','platform':'抖音','business_line':'软件'})
        self.future=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=10)).isoformat(timespec='seconds')
    def tearDown(self):self.tmp.cleanup()
    def customer(self,name):
        return self.svc.save(self.owner,'customer',{'account_id':self.account['id'],'name':name,'need':'软件','stage':'待跟进','owner':'owner'})
    def doc(self):
        return self.svc.save(self.owner,'knowledge',{'account_id':self.account['id'],'title':'迁移说明','business_line':'软件',
                   'content':'迁移数据之前先执行完整备份。','source':'企业手册','valid_until':self.future})

    def test_restore_replays_deletion_and_keeps_current_users_and_counters(self):
        deleted=self.customer('应当保持删除');kept=self.customer('应该恢复')
        backup=self.store.backup()
        self.svc.action(self.owner,'delete',deleted['id'])
        newuser=self.svc.create_user({'name':'newuser','password':'restore-test-password','role':'客服','accounts':[self.account['id']]},self.owner)
        self.store.secret('token:'+self.account['id'],'DO_NOT_RESTORE')
        with self.store.connect() as db:db.execute('INSERT INTO quota_usage VALUES (?,?,?,?)',('opaque-bucket','job-after-backup',1,'ACCEPTED'))
        self.store.setting('embedding_budget',{'day':now()[:10],'used':8})
        self.customer('备份之后的新记录')
        result=self.svc.backups.restore(self.owner,backup,'restore-test-password')
        names=[r['name'] for r in self.svc.list(self.owner,'customer')]
        self.assertEqual(names,['应该恢复']);self.assertGreater(result['removed_by_deletion_replay'],0)
        self.assertTrue(self.svc.current_user(newuser['id'])['active'])
        self.assertEqual(self.store.secret('token:'+self.account['id']),'')
        self.assertEqual(self.store.get(self.account['id'])['status'],'恢复后未授权')
        self.assertTrue(self.store.setting('policy')['paused'])
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM quota_usage').fetchone()[0],1)
        self.assertEqual(self.store.setting('embedding_budget')['used'],8)

    def test_transaction_checks_prevent_dangling_or_cross_account_references(self):
        customer=self.customer('关联测试')
        self.svc.action(self.owner,'delete',customer['id'])
        with self.assertRaisesRegex(ValueError,'关联记录已删除'):
            self.store.put('task',{'title':'过期页面提交','customer_id':customer['id']},self.account['id'])
        other=self.svc.save(self.owner,'account',{'name':'其他账号','platform':'B站','business_line':'软件'})
        customer=self.customer('有效客户')
        with self.assertRaisesRegex(ValueError,'同一经营账号'):
            self.store.put('task',{'title':'错误路由','customer_id':customer['id']},other['id'])

    def test_restore_rejects_wrong_password_path_and_corrupt_backup(self):
        backup=self.store.backup();before=self.customer('当前资料')
        with self.assertRaises(PermissionError):self.svc.backups.restore(self.owner,backup,'wrong-password')
        with self.assertRaises(ValueError):self.svc.backups.restore(self.owner,'../workbench.sqlite3','restore-test-password')
        file=self.store.directory/'backups'/backup;file.write_bytes(b'not sqlite')
        with self.assertRaises(Exception):self.svc.backups.restore(self.owner,backup,'restore-test-password')
        self.assertEqual(self.store.get(before['id'])['name'],'当前资料')

    def test_restore_stops_when_deletion_ledger_is_damaged(self):
        backup=self.store.backup();customer=self.customer('保留当前')
        (self.store.directory/'privacy-ledger.jsonl').write_text('damaged\n')
        with self.assertRaisesRegex(ValueError,'删除日志损坏'):self.svc.backups.restore(self.owner,backup,'restore-test-password')
        self.assertEqual(self.store.get(customer['id'])['name'],'保留当前')

    def test_maintenance_drains_requests_and_blocks_new_work(self):
        gate=MaintenanceGate();started=threading.Event();release=threading.Event();exclusive=threading.Event()
        def reader():
            with gate.operation():started.set();release.wait(3)
        def restore():
            with gate.exclusive():exclusive.set()
        r=threading.Thread(target=reader);r.start();started.wait(2)
        w=threading.Thread(target=restore);w.start()
        for _ in range(100):
            if gate.maintenance:break
            time.sleep(.005)
        with self.assertRaises(ValueError):
            with gate.operation():pass
        self.assertFalse(exclusive.is_set());release.set();r.join();w.join();self.assertTrue(exclusive.is_set())

    def configure_embedding(self):
        self.svc.settings(self.owner,{'embedding':{'url':'https://models.example.invalid/embeddings','name':'test-model','enabled':True,'daily_limit':10}})
    def test_semantic_retrieval_recalls_nonlexical_query_with_valid_vectors(self):
        doc=self.doc();self.svc.action(self.owner,'publish',doc['id']);self.configure_embedding()
        def response(url,body,headers):return {'data':[{'index':i,'embedding':[1.0,0.0,0.0]} for i in range(len(body['input']))]}
        with patch('app.model_gateway.remote_json',side_effect=response) as request:
            result=self.svc.knowledge.build_semantic(self.owner,self.account['id']);self.assertEqual(result['indexed'],1)
            found=self.svc.knowledge.search(self.owner,self.account['id'],'migration-before-moving')
            self.assertEqual(found[0]['id'],doc['id']);self.assertIn('语义模型',found[0]['retrieval'])
            self.assertEqual(request.call_count,2)

    def test_embedding_validation_budget_and_fallback(self):
        self.configure_embedding();self.store.setting('embedding_budget',{'day':now()[:10],'used':10})
        with patch('app.model_gateway.remote_json') as request:
            with self.assertRaisesRegex(ValueError,'预算'):ModelGateway(self.store).embed(self.account['id'],['query'])
            request.assert_not_called()
        for vector in ([0,0],[float('nan'),1],[True,1],['x',1]):
            with self.assertRaises(ValueError):normalized(vector)

    def test_semantic_failure_is_explicitly_degraded_to_local_search(self):
        doc=self.doc();self.svc.action(self.owner,'publish',doc['id']);self.configure_embedding()
        with patch('app.model_gateway.remote_json',return_value={'data':[{'index':0,'embedding':[1.0,0.0]}]}):
            self.svc.knowledge.build_semantic(self.owner,self.account['id'])
        with patch('app.model_gateway.remote_json',side_effect=ValueError('模拟服务故障')):
            results=self.svc.knowledge.search(self.owner,self.account['id'],'迁移数据')
            self.assertTrue(results);self.assertIn('降级',results[0]['degraded']);self.assertIn('本地词项',results[0]['retrieval'])

    def test_rerank_uses_provider_indices_and_rejects_duplicates(self):
        self.svc.settings(self.owner,{'reranker':{'url':'https://models.example.invalid/rerank','name':'test-ranker','enabled':True,'daily_limit':10}})
        candidates=[{'id':'a','content':'first'},{'id':'b','content':'second'}]
        with patch('app.model_gateway.remote_json',return_value={'results':[{'index':1,'relevance_score':.9},{'index':0,'relevance_score':.1}]}):
            self.assertEqual(ModelGateway(self.store).rerank(self.account['id'],'q',candidates)[0]['id'],'b')
        with patch('app.model_gateway.remote_json',return_value={'results':[{'index':1,'relevance_score':.9},{'index':1,'relevance_score':.1}]}):
            with self.assertRaisesRegex(ValueError,'索引'):ModelGateway(self.store).rerank(self.account['id'],'q',candidates)


if __name__=='__main__':unittest.main()
