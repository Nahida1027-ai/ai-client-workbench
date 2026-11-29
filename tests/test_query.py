import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from app.store import Store,SCHEMA_VERSION
from app.service import Service


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'query-test-password'})
        self.a=self.svc.save(self.owner,'account',{'name':'甲','platform':'B站','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'乙','platform':'抖音','business_line':'软件'})
        self.operator=self.svc.create_user({'name':'operator','password':'query-test-password','role':'运营','accounts':[self.a['id']]},self.owner)
    def tearDown(self):self.tmp.cleanup()
    def source(self,text,account=None):
        return self.svc.save(self.owner,'source',{'account_id':account or self.a['id'],'content_text':text,'source_type':'主动咨询记录','collection_basis':'合成测试'})
    def test_paging_has_exact_total_and_stable_tie_break_without_duplicates(self):
        for i in range(77):self.source('软件安装咨询编号'+str(i))
        self.source('另一账号的秘密',self.b['id'])
        ids=[];cursor=''
        while True:
            result=self.svc.records.page(self.operator,'source',cursor=cursor,limit=13)
            self.assertEqual(result['total'],77);ids.extend(r['id'] for r in result['items'])
            if not result['has_more']:break
            cursor=result['next_cursor']
        self.assertEqual(len(ids),77);self.assertEqual(len(set(ids)),77)
    def test_chinese_substring_normalization_multiple_terms_and_exact_verification(self):
        a=self.source('软件安装。上海客户，型号ＡＢＣ。')
        self.source('软件安；件安装。这是分开的三字片段，不是连续需求')
        for query in ('软件安装','上海 ABC','型号abc','装','安装'):
            result=self.svc.records.page(self.owner,'source',query=query)
            self.assertIn(a['id'],[r['id'] for r in result['items']])
        self.assertEqual([r['id'] for r in self.svc.records.page(self.owner,'source',query='软件安装')['items']],[a['id']])
        self.assertEqual(self.svc.records.page(self.owner,'source',query='" OR * SELECT')['items'],[])
    def test_cursor_cannot_be_tampered_reused_across_account_query_user_or_revocation(self):
        self.source('软件1');self.source('软件2');result=self.svc.records.page(self.owner,'source',query='软件',limit=1)
        cursor=result['next_cursor'];self.assertTrue(cursor)
        for user,kind,account,query,token in [(self.owner,'source','', '不同',cursor),(self.operator,'source','','软件',cursor),
          (self.owner,'source',self.a['id'],'软件',cursor),(self.owner,'source','','软件',cursor[:-3]+'xyz')]:
            with self.assertRaises(ValueError):self.svc.records.page(user,kind,account,query,token,1)
        result=self.svc.records.page(self.operator,'source',limit=1)
        self.operator['accounts']=[]
        with self.assertRaises(ValueError):self.svc.records.page(self.operator,'source',cursor=result['next_cursor'])
        with self.assertRaises(PermissionError):self.svc.records.page(self.operator,'source',self.a['id'])
    def test_index_has_no_plaintext_and_is_account_keyed_and_removed_on_delete(self):
        text='UNIQUE_PRIVATE_客户13500000000'
        a=self.source(text);b=self.source(text,self.b['id'])
        self.assertNotEqual(self.store.query.tokens(a),self.store.query.tokens(b))
        with self.store.connect() as db:
            self.assertIsNone(db.execute('SELECT terms FROM blind_search LIMIT 1').fetchone()[0])
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertNotIn(text.encode(),Path(self.store.path).read_bytes())
        self.svc.delete_record(self.owner,a)
        self.assertEqual(self.svc.records.page(self.operator,'source',query='13500000000')['items'],[])
        with self.store.connect() as db:self.assertIsNone(db.execute('SELECT 1 FROM record_index WHERE record_id=?',(a['id'],)).fetchone())
    def test_legacy_index_backfill_is_visible_and_dual_account_scope_precedes_total(self):
        a=self.source('历史来源')
        with self.store.connect() as db:self.store.query.remove(db,a['id'])
        pending=self.svc.records.page(self.owner,'source',query='历史');self.assertFalse(pending['search_ready']);self.assertEqual(pending['index_pending'],1)
        self.assertEqual(self.svc.records.page(self.operator,'source')['total'],1)
        self.store.query.rebuild();self.assertTrue(self.svc.records.page(self.owner,'source',query='历史')['search_ready'])
        c1=self.svc.save(self.owner,'customer',{'account_id':self.a['id'],'name':'甲客户','need':'咨询软件','stage':'待跟进','owner':'owner'})
        c2=self.svc.save(self.owner,'customer',{'account_id':self.b['id'],'name':'乙客户','need':'咨询软件','stage':'待跟进','owner':'owner'})
        self.svc.customer_links.link(self.owner,c1['id'],c2['id'],'测试客户明确确认是同一人')
        self.assertEqual(self.svc.records.page(self.operator,'identity_link')['total'],0)
        self.assertEqual(self.svc.records.page(self.owner,'identity_link')['total'],1)
    def test_backup_restores_matching_index_key_and_auditor_cannot_search_plaintext(self):
        a=self.source('恢复后的可检索内容');backup=self.store.backup()
        self.source('未备份资料');self.svc.backups.restore(self.owner,backup,'query-test-password')
        self.assertEqual(self.svc.records.page(self.owner,'source',query='可检索')['items'][0]['id'],a['id'])
        auditor=self.svc.create_user({'name':'auditor','password':'query-test-password','role':'审计只读','accounts':[self.a['id']]},self.owner)
        with self.assertRaises(PermissionError):self.svc.records.page(auditor,'source',query='可检索')
        record=self.svc.records.page(auditor,'source')['items'][0];self.assertNotIn('content_text',record)
    def test_queue_pagination_and_full_internal_iteration(self):
        for i in range(47):
            self.svc.imports.preview(self.owner,{'account_id':self.a['id'],'basis':'合成测试','text':'content_text\n测试行'+str(i)})
        first=self.svc.records.page(self.operator,'import_job',limit=30);self.assertEqual(first['total'],47)
        second=self.svc.records.page(self.operator,'import_job',cursor=first['next_cursor'],limit=30)
        self.assertEqual(len(second['items']),17);self.assertFalse(second['has_more'])
        self.assertEqual(len(list(self.svc.records.iter_all(self.operator,'import_job'))),47)
    def test_dashboard_counts_include_all_scoped_rows_and_missing_index_fallback(self):
        import datetime as dt
        for account,status in [(self.a['id'],'已确认'),(self.a['id'],'已排除'),(self.b['id'],'待复核')]:
            source=self.source(status,account);lead=self.store.put('lead',{'source_id':source['id'],'name':'合成需求','status':status,'grade':'A'},account)
            if status=='已确认':
                with self.store.connect() as db:self.store.query.remove(db,lead['id'])
        self.svc.save(self.owner,'task',{'account_id':self.a['id'],'title':'已到期','owner':'测试运营','due_at':(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=1)).isoformat()})
        scoped=self.svc.statistics(self.operator);self.assertEqual((scoped['sources'],scoped['leads'],scoped['confirmed'],scoped['pending']),(2,2,1,0))
        self.assertEqual((scoped['a_precision'],scoped['a_reviewed'],scoped['tasks_open'],scoped['overdue']),(50.0,2,1,1))
        self.assertEqual(self.svc.statistics(self.owner)['leads'],3)
