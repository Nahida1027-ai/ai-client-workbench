import base64
from contextlib import closing
import datetime as dt
import io
import json
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from app.store import Store,now,SCHEMA_VERSION
from app.security import protect
from pathlib import Path
from app.service import Service
from app.knowledge import chunks,extract_file,local_vector


class FixtureAdapter:
    """Synthetic contract adapter for unit tests only. Never imported by application code."""
    def __init__(self,result='ACCEPTED',limit=1):self.result=result;self.limit=limit;self.calls=0
    def is_verified(self,account):return True
    def check_window(self,account,conv,purpose):return []
    def quota_rules(self,account,conv,purpose):return [{'bucket':'test-global-day','limit':self.limit}]
    def send(self,account,conv,draft,job_id):
        self.calls+=1
        if self.result=='TIMEOUT':raise TimeoutError('ambiguous acceptance')
        return {'status':self.result,'message_id':'fixture-message'}


class AdvancedTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'advanced-test-password'})
        self.a=self.svc.save(self.owner,'account',{'name':'抖音软件','platform':'抖音','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'B站软件','platform':'B站','business_line':'软件'})
        self.future=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=10)).isoformat(timespec='seconds')
    def tearDown(self):self.tmp.cleanup()
    def doc(self,**kw):
        data={'account_id':self.a['id'],'title':'软件安装','business_line':'软件','content':'软件安装使用企业官方安装包。','source':'企业手册','keywords':'软件,安装','valid_until':self.future}
        data.update(kw);return self.svc.save(self.owner,'knowledge',data)
    def customer(self,account_id=None):
        return self.svc.save(self.owner,'customer',{'account_id':account_id or self.a['id'],'name':'测试客户','identity':'test-identity','need':'软件咨询','stage':'待跟进','owner':'owner'})
    def prepared(self,adapter=None):
        account=self.store.get(self.a['id']);account.update(status='已授权',application_id='test-app',expires_at=self.future)
        self.store.put('account',account,'',account['id'],account['version'])
        conv=self.svc.save(self.owner,'conversation',{'account_id':self.a['id'],'identity':'test-id','name':'合成测试','question':'安装软件','basis':'合成测试'})
        conv['origin']='官方接口';conv=self.store.put('conversation',conv,conv['account_id'],conv['id'],conv['version'])
        permission=self.store.put('permission',{'identity':'test-id','purpose':'service_reply','origin':'official','verified':True,'status':'有效','expires_at':self.future,'application_id':'test-app'},self.a['id'])
        draft=self.svc.create_draft(self.owner,conv)
        draft=self.svc.action(self.owner,'approve_draft',draft['id'],{'reason':'人工确认测试文本'})
        self.store.setting('policy',{'paused':False,'daily_send_budget':20})
        self.svc.delivery.adapters['抖音']=adapter or FixtureAdapter()
        return conv,draft,permission
    def another_draft(self,conv):
        draft=self.svc.create_draft(self.owner,conv)
        return self.svc.action(self.owner,'approve_draft',draft['id'],{'reason':'人工确认测试文本'})

    def test_file_txt_docx_and_validation(self):
        encoded=base64.b64encode('软件使用说明'.encode()).decode()
        self.assertEqual(extract_file('说明.txt',encoded)['text'],'软件使用说明')
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:
            archive.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>软件安装手册</w:t></w:r></w:p></w:body></w:document>')
        self.assertIn('软件安装',extract_file('手册.docx',base64.b64encode(data.getvalue()).decode())['text'])
        for filename,payload in [('bad.exe',encoded),('fake.pdf',encoded),('fake.docx',encoded),('file.txt','INVALID BASE64')]:
            with self.assertRaises(ValueError):extract_file(filename,payload)

    def test_pdf_extract_real_text_and_reject_scan(self):
        from pypdf import PdfWriter
        from pypdf.generic import NameObject,DictionaryObject,DecodedStreamObject
        writer=PdfWriter();page=writer.add_blank_page(width=300,height=300)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        stream=DecodedStreamObject();stream.set_data(b'BT /F1 12 Tf 20 250 Td (Software install instructions for customers) Tj ET')
        page[NameObject('/Contents')]=writer._add_object(stream)
        data=io.BytesIO();writer.write(data)
        self.assertIn('Software install',extract_file('text.pdf',base64.b64encode(data.getvalue()).decode())['text'])
        empty=PdfWriter();empty.add_blank_page(200,200);data=io.BytesIO();empty.write(data)
        with self.assertRaisesRegex(ValueError,'OCR'):extract_file('scan.pdf',base64.b64encode(data.getvalue()).decode())

    def test_chunks_preserve_every_character_and_offsets(self):
        text=('第一部分。安装说明\n'*300)+'结束'
        seen=set()
        for chunk in chunks(text):
            self.assertEqual(text[chunk['start']:chunk['end']],chunk['text'])
            self.assertLessEqual(len(chunk['text']),500)
            seen.update(range(chunk['start'],chunk['end']))
        self.assertEqual(len(seen),len(text));self.assertAlmostEqual(sum(x*x for x in local_vector(text).values()),1,places=4)

    def test_schema_v1_upgrade_preserves_existing_encrypted_record(self):
        folder=Path(self.tmp.name)/'legacy';folder.mkdir()
        with closing(sqlite3.connect(folder/'workbench.sqlite3')) as db:
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,kind TEXT,account_id TEXT,payload TEXT,version INTEGER,created_at TEXT,updated_at TEXT)')
            db.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?)',('legacy','knowledge','',protect(json.dumps({'title':'旧版知识'})),1,now(),now()))
            db.execute('PRAGMA user_version=1');db.commit()
        migrated=Store(folder)
        self.assertEqual(migrated.get('legacy')['title'],'旧版知识')
        with migrated.connect() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],SCHEMA_VERSION)
            self.assertEqual(db.execute('SELECT count(*) FROM knowledge_chunks').fetchone()[0],0)

    def test_history_restore_creates_new_unpublished_version(self):
        doc=self.doc();published=self.svc.action(self.owner,'publish',doc['id'])
        edited=self.svc.save(self.owner,'knowledge',dict(published,content='更新后的软件资料'),doc['id'],published['version'])
        history=self.svc.knowledge.history(self.owner,doc['id']);self.assertEqual(len(history),3)
        restored=self.svc.knowledge.restore(self.owner,doc['id'],published['version'])
        self.assertEqual(restored['status'],'草稿');self.assertEqual(restored['content'],doc['content'])
        self.assertGreater(restored['version'],edited['version'])
        self.assertEqual(self.svc.knowledge.search(self.owner,self.a['id'],'安装软件'),[])

    def test_hybrid_search_filters_scope_and_stale_versions(self):
        doc=self.doc(content='产品背景介绍。'*100+'特殊安装步骤：先备份再安装软件。')
        self.svc.action(self.owner,'publish',doc['id'])
        private=self.doc(account_id=self.b['id'],content='安装软件账号二机密')
        self.svc.action(self.owner,'publish',private['id'])
        result=self.svc.knowledge.search(self.owner,self.a['id'],'特殊安装步骤')
        self.assertTrue(result);self.assertTrue(all(r['id']==doc['id'] for r in result))
        self.assertTrue(any('先备份' in r['content'] for r in result))
        self.svc.action(self.owner,'archive',doc['id'])
        self.assertEqual(self.svc.knowledge.search(self.owner,self.a['id'],'安装'),[])

    def test_doc_delete_removes_history_and_encrypted_index(self):
        doc=self.doc();self.svc.action(self.owner,'publish',doc['id'])
        self.svc.action(self.owner,'delete',doc['id'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM record_versions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM knowledge_chunks').fetchone()[0],0)

    def test_customer_association_evidence_acl_and_undo(self):
        a=self.customer();b=self.customer(self.b['id'])
        with self.assertRaises(ValueError):self.svc.customer_links.link(self.owner,a['id'],b['id'],'同名')
        link=self.svc.customer_links.link(self.owner,a['id'],b['id'],'客户本人确认两个平台账号都属于本人')
        self.assertEqual(len(self.svc.customer_links.related(self.owner,a['id'])),2)
        operator=self.svc.create_user({'name':'operator','password':'advanced-test-password','role':'运营','accounts':[self.a['id']]},self.owner)
        self.assertEqual(self.svc.list(operator,'identity_link'),[])
        with self.assertRaises(PermissionError):self.svc.get(operator,link['id'])
        self.assertEqual(self.svc.list(self.owner,'permission'),[])
        self.svc.customer_links.unlink(self.owner,link['id'],'客户说明此前关联信息有误')
        self.assertEqual(len(self.svc.customer_links.related(self.owner,a['id'])),1)

    def test_pending_evidence_cannot_grant_permission(self):
        record=self.svc.delivery.permissions(self.owner,{'account_id':self.a['id'],'identity':'test-id','purpose':'service_reply',
               'evidence':'手工记录的用户授权说明，需要平台核验','expires_at':self.future,'verified':True,'origin':'official'})
        self.assertFalse(record['verified']);self.assertEqual(record['status'],'待平台核验')

    def test_first_user_cannot_create_ownerless_workspace(self):
        other=Service(Store(Path(self.tmp.name)/'other'))
        created=other.create_user({'name':'first','password':'advanced-test-password','role':'审计只读'})
        self.assertEqual(created['role'],'所有者')

    def test_permission_without_application_namespace_is_not_valid(self):
        conv,_,permission=self.prepared()
        account=self.store.get(self.a['id']);account.pop('application_id')
        permission.pop('application_id')
        self.store.put('permission',permission,permission['account_id'],permission['id'],permission['version'])
        self.assertIsNone(self.svc.delivery.valid_permission(account,conv,'service_reply'))

    def test_delivery_idempotency_and_quota(self):
        adapter=FixtureAdapter();conv,draft,_=self.prepared(adapter)
        job=self.svc.delivery.request(self.owner,draft['id']);self.assertEqual(job['status'],'QUEUED')
        self.assertEqual(self.svc.delivery.request(self.owner,draft['id'])['id'],job['id'])
        self.assertEqual(self.svc.delivery.dispatch(self.owner,job['id'])['status'],'ACCEPTED')
        another=self.svc.delivery.request(self.owner,self.another_draft(conv)['id'])
        self.assertEqual(self.svc.delivery.dispatch(self.owner,another['id'])['status'],'BLOCKED')
        self.assertEqual(adapter.calls,1)

    def test_timeout_unknown_holds_quota_and_never_retries(self):
        adapter=FixtureAdapter('TIMEOUT');conv,draft,_=self.prepared(adapter)
        job=self.svc.delivery.request(self.owner,draft['id'])
        self.assertEqual(self.svc.delivery.dispatch(self.owner,job['id'])['status'],'UNKNOWN')
        self.svc.delivery.dispatch(self.owner,job['id']);self.assertEqual(adapter.calls,1)
        another=self.svc.delivery.request(self.owner,self.another_draft(conv)['id'])
        self.assertEqual(self.svc.delivery.dispatch(self.owner,another['id'])['status'],'BLOCKED')
        result=self.svc.delivery.reconcile(self.owner,job['id'],'CONFIRMED_NOT_SENT','已在官方界面人工核对，确认未发送')
        self.assertEqual(result['status'],'CONFIRMED_NOT_SENT')
        self.assertEqual(adapter.calls,1)

    def test_takeover_and_revoke_cancel_queued_job(self):
        conv,draft,permission=self.prepared()
        job=self.svc.delivery.request(self.owner,draft['id'])
        self.svc.action(self.owner,'takeover',conv['id'])
        self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'CANCELLED')
        self.svc.delivery.revoke(self.owner,permission['id'],'用户明确表示撤销此前服务授权')
        self.assertFalse(self.store.get(permission['id'])['verified'])

    def test_concurrent_dispatch_calls_connector_once(self):
        adapter=FixtureAdapter(limit=10);_,draft,_=self.prepared(adapter)
        job=self.svc.delivery.request(self.owner,draft['id']);errors=[]
        def send():
            try:self.svc.delivery.dispatch(self.owner,job['id'])
            except Exception as e:errors.append(str(e))
        threads=[threading.Thread(target=send) for _ in range(4)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(errors,[]);self.assertEqual(adapter.calls,1)

    def test_restart_marks_inflight_unknown(self):
        _,draft,_=self.prepared();job=self.svc.delivery.request(self.owner,draft['id'])
        with self.store.connect() as db:db.execute("UPDATE delivery_jobs SET status='CALLING' WHERE id=?",(job['id'],))
        self.svc.delivery.recover()
        self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'UNKNOWN')

    def test_active_call_cannot_be_reconciled_as_unsent(self):
        _,draft,_=self.prepared();job=self.svc.delivery.request(self.owner,draft['id'])
        with self.store.connect() as db:db.execute("UPDATE delivery_jobs SET status='CALLING' WHERE id=?",(job['id'],))
        with self.assertRaisesRegex(ValueError,'正在调用'):
            self.svc.delivery.reconcile(self.owner,job['id'],'CONFIRMED_NOT_SENT','不能对仍在调用的任务提前释放额度')

    def test_privacy_deletion_cannot_reset_used_platform_quota(self):
        adapter=FixtureAdapter();conv,draft,_=self.prepared(adapter)
        job=self.svc.delivery.request(self.owner,draft['id']);self.svc.delivery.dispatch(self.owner,job['id'])
        self.svc.action(self.owner,'delete',draft['id'])
        next_job=self.svc.delivery.request(self.owner,self.another_draft(conv)['id'])
        self.assertEqual(self.svc.delivery.dispatch(self.owner,next_job['id'])['status'],'BLOCKED')
        self.assertEqual(adapter.calls,1)
    def test_accepted_inflight_receipt_keeps_quota_without_recreating_deleted_conversation(self):
        adapter=FixtureAdapter();conv,draft,_=self.prepared(adapter)
        def reply_after_deletion(account,conversation,message,job_id):
            self.svc.delete_record(self.owner,self.svc.get(self.owner,conv['id']))
            return {'status':'ACCEPTED','message_id':'fixture-minimal-receipt'}
        adapter.send=reply_after_deletion
        job=self.svc.delivery.request(self.owner,draft['id']);result=self.svc.delivery.dispatch(self.owner,job['id'])
        self.assertEqual(result['status'],'ACCEPTED');self.assertTrue(result['privacy_deleted'])
        self.assertNotIn('test-id',json.dumps(result));self.assertEqual(self.svc.list(self.owner,'activity'),[])
        with self.assertRaises(ValueError):self.svc.get(self.owner,conv['id'])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM quota_usage WHERE job_id=? AND status='ACCEPTED'",(job['id'],)).fetchone()[0],2)


if __name__=='__main__':unittest.main()
