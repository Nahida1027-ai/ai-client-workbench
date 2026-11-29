import unittest
from app.service import Service
from app.store import Store,SCHEMA_VERSION
from tests import test_query as fixtures


class SearchReadinessTests(unittest.TestCase):
    setUp=fixtures.QueryTests.setUp
    tearDown=fixtures.QueryTests.tearDown
    source=fixtures.QueryTests.source
    def test_missing_stale_zero_and_null_metadata_fail_closed_with_exact_scope_count(self):
        values=[self.source('历史索引校验'+str(i)) for i in range(5)]
        outside=self.source('另一账号尚未索引',self.b['id'])
        with self.store.connect() as db:
            self.store.query.remove(db,values[0]['id']);self.store.query.remove(db,outside['id'])
            db.execute('UPDATE record_index SET version=0 WHERE record_id=?',(values[1]['id'],))
            db.execute('UPDATE record_index SET search_version=0 WHERE record_id=?',(values[2]['id'],))
            db.execute('UPDATE record_index SET version=NULL WHERE record_id=?',(values[3]['id'],))
            db.execute('UPDATE record_index SET search_version=NULL WHERE record_id=?',(values[4]['id'],))
        scoped=self.svc.records.page(self.operator,'source',query='索引')
        self.assertFalse(scoped['search_ready']);self.assertEqual(scoped['index_pending'],5);self.assertEqual(scoped['items'],[])
        all_accounts=self.svc.records.page(self.owner,'source',query='索引');self.assertEqual(all_accounts['index_pending'],6)
        # Rebuilding must repair NULL and stale versions too, not leave an unfinishable upgrade.
        for _ in range(20):
            if not self.store.query.rebuild():break
        self.assertTrue(self.svc.records.page(self.operator,'source',query='索引')['search_ready'])
    def test_missing_dual_account_metadata_cannot_expose_a_link_to_unassigned_account(self):
        customers=[]
        for a in (self.a,self.b):customers.append(self.svc.save(self.owner,'customer',{'account_id':a['id'],'name':'同一合成客户','need':'软件咨询','stage':'待跟进','owner':'owner'}))
        link=self.svc.customer_links.link(self.owner,customers[0]['id'],customers[1]['id'],'合成测试中双侧人工核实证据')
        with self.store.connect() as db:self.store.query.remove(db,link['id'])
        result=self.svc.records.page(self.operator,'identity_link',query='人工')
        self.assertFalse(result['search_ready']);self.assertEqual(result['items'],[])
        self.store.query.rebuild();self.assertEqual(self.svc.records.page(self.operator,'identity_link',query='人工')['items'],[])
        self.assertEqual(self.svc.records.page(self.owner,'identity_link',query='人工')['items'][0]['id'],link['id'])
    def test_older_rare_match_uses_full_index_and_exact_text_rejects_fragment_false_positive(self):
        target=self.source('软件安装，特殊需求样本唯一词，型号ＡＢＣ，联系电话13812345678')
        false_positive=self.source('软件安；件安装；不构成同一原文连续内容')
        for i in range(115):self.source('最近的无关数据第'+str(i)+'条')
        found=self.svc.records.page(self.operator,'source',query='软件安装 abc')
        self.assertEqual([r['id'] for r in found['items']],[target['id']]);self.assertFalse(found['has_more'])
        exact=self.svc.records.page(self.operator,'source',query='软件安装')
        self.assertNotIn(false_positive['id'],[r['id'] for r in exact['items']]);self.assertEqual(len(exact['items']),1)
        self.assertEqual(self.svc.records.page(self.operator,'source',query='13812345678')['items'],[])
    def test_sparse_index_candidates_continue_after_one_thousand_false_positives(self):
        target=self.source('这是完整的软件安装需求')
        with self.store.connect() as db:
            db.execute('UPDATE records SET updated_at=? WHERE id=?',('2000-01-01T00:00:00+00:00',target['id']))
            for _ in range(1008):self.store.put('source',{'content_text':'软件安；件安装；片段不能冒充完整原文','source_type':'主动咨询记录','collection_basis':'合成检索测试'},self.a['id'],db=db)
        first=self.svc.records.page(self.operator,'source',query='软件安装')
        self.assertEqual(first['items'],[]);self.assertTrue(first['has_more']);self.assertEqual(first['scanned'],1000)
        second=self.svc.records.page(self.operator,'source',query='软件安装',cursor=first['next_cursor'])
        self.assertEqual([r['id'] for r in second['items']],[target['id']]);self.assertFalse(second['has_more'])
    def test_common_search_continues_pages_without_skipping_or_repeating(self):
        expected={self.source('本账号的软件咨询'+str(i))['id'] for i in range(71)}
        self.source('其他账号的软件咨询',self.b['id']);seen=[];cursor=''
        while True:
            result=self.svc.records.page(self.operator,'source',query='软件',cursor=cursor,limit=11)
            self.assertIsNone(result['total']);self.assertTrue(result['search_ready']);seen.extend(r['id'] for r in result['items'])
            if not result['has_more']:break
            cursor=result['next_cursor']
        self.assertEqual(set(seen),expected);self.assertEqual(len(seen),len(expected))
    def test_schema10_upgrade_creates_covering_indexes_without_changing_payload_or_search(self):
        target=self.source('升级前的可检索加密记录')
        with self.store.connect() as db:
            saved=tuple(db.execute('SELECT payload,version FROM records WHERE id=?',(target['id'],)).fetchone())
            db.execute('DROP INDEX ix_records_readiness');db.execute('DROP INDEX ix_index_readiness');db.execute('PRAGMA user_version=10')
        upgraded=Store(self.tmp.name);svc=Service(upgraded)
        with upgraded.connect() as db:
            self.assertEqual(tuple(db.execute('SELECT payload,version FROM records WHERE id=?',(target['id'],)).fetchone()),saved)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],SCHEMA_VERSION)
        result=svc.records.page(self.owner,'source',query='升级前');self.assertEqual(result['items'][0]['id'],target['id'])
