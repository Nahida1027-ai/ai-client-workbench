import http.client
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
import csv
import io
from app.store import Store
from app.service import Service
from app.server import LocalServer
from tests import mfa_client


class HttpSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.server=LocalServer(Service(Store(self.tmp.name)))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.cookie='';self.csrf='';self.mfa_session={}
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def request(self,path,data=None,headers=None):
        data=mfa_client.prepare(self.server,path,data,self.mfa_session)
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        h={'Host':f'127.0.0.1:{self.server.server_port}','Origin':self.server.origin,'Content-Type':'application/json',
           'X-CSRF':self.csrf,'Cookie':self.cookie,**(headers or {})}
        conn.request('POST' if data is not None else 'GET',path,json.dumps(data).encode() if data is not None else None,h)
        response=conn.getresponse();status=response.status;cookie=response.getheader('Set-Cookie');body=response.read();conn.close()
        try:body=json.loads(body)
        except ValueError:pass
        if cookie:self.cookie=cookie.split(';')[0]
        if isinstance(body,dict) and body.get('csrf'):self.csrf=body['csrf']
        if status==200 and path in ('/api/login','/api/setup'):
            self.mfa_session.update(cookie=self.cookie,csrf=self.csrf)
            body=mfa_client.complete_login(self.server,self.mfa_session,body,data['password'])
            self.cookie=self.mfa_session['cookie'];self.csrf=self.mfa_session['csrf']
        return status,body
    def setup_owner(self):
        return self.request('/api/setup',{'name':'owner','password':'http-password-test'}, {'X-Launch-Key':self.server.launch_key})
    def test_first_run_requires_launch_key(self):
        status,_=self.request('/api/setup',{'name':'owner','password':'http-password-test'})
        self.assertEqual(status,403);self.assertEqual(self.setup_owner()[0],200)
    def test_auth_csrf_origin_and_dns_rebinding(self):
        self.assertEqual(self.request('/api/records/account')[0],403)
        self.setup_owner()
        self.assertEqual(self.request('/api/stats')[0],200)
        self.assertEqual(self.request('/api/settings',{}, {'X-CSRF':'wrong'})[0],403)
        self.assertEqual(self.request('/api/settings',{}, {'Origin':'https://evil.invalid'})[0],403)
        self.assertEqual(self.request('/api/stats',headers={'Host':'evil.invalid'})[0],403)
    def test_logout_invalidates_session(self):
        self.setup_owner();self.assertEqual(self.request('/api/logout',{})[0],200)
        self.assertEqual(self.request('/api/me')[0],403)
    def test_export_protects_against_csv_formula_injection(self):
        self.setup_owner()
        self.request('/api/records/account',{'record':{'name':'=HYPERLINK("bad")','platform':'B站','business_line':'测试'}})
        status,result=self.request('/api/export',{'kind':'account','password':'http-password-test'})
        self.assertEqual(status,200);self.assertIn("'=HYPERLINK",result['csv'])
    def test_client_cannot_modify_generated_lead_or_read_secret(self):
        self.setup_owner()
        status,_=self.request('/api/records/lead',{'record':{'score':100,'contact_status':'ALLOWED'}})
        self.assertEqual(status,403)
        self.server.service.store.secret('model_key','VERY_PRIVATE_API_KEY')
        _,result=self.request('/api/settings')
        self.assertNotIn('VERY_PRIVATE_API_KEY',json.dumps(result));self.assertTrue(result['model_key_set'])
    def test_static_assets_are_local_and_path_safe(self):
        status,body=self.request('/')
        self.assertEqual(status,200);self.assertIn(b'/app.js',body)
        self.assertEqual(self.request('/../store.py')[0],404)
    def test_async_import_and_analytics_and_contract_require_session(self):
        self.assertEqual(self.request('/api/openapi.json')[0],403)
        self.setup_owner();_,account=self.request('/api/records/account',{'record':{'name':'测试账号','platform':'B站','business_line':'软件'}})
        payload={'account_id':account['id'],'basis':'用户主动提供的官方导出测试','text':'原文\n如何安装软件\n','mapping':{'content_text':'原文'}}
        status,job=self.request('/api/imports/preview',payload);self.assertEqual(status,200)
        self.assertEqual(self.request('/api/imports/commit',{'id':job['id']})[0],400)
        self.assertEqual(self.request('/api/imports/commit',{'id':job['id'],'version':job['version']})[0],200)
        self.server.service.imports.process();_,result=self.request('/api/imports/job?id='+job['id'])
        self.assertEqual(result['status'],'COMPLETED');self.assertNotIn('如何安装软件',json.dumps(result,ensure_ascii=False))
        self.assertEqual(self.request('/api/analytics?days=30')[0],200)
        self.assertEqual(self.request('/api/analytics?days=400')[0],400)
        status,spec=self.request('/api/openapi.json');self.assertEqual(status,200);self.assertEqual(spec['servers'][0]['url'],self.server.origin)
    def test_server_paging_single_read_and_streamed_csv_scope_and_zero(self):
        self.setup_owner();_,a=self.request('/api/records/account',{'record':{'name':'甲','platform':'B站','business_line':'软件'}})
        _,b=self.request('/api/records/account',{'record':{'name':'乙','platform':'抖音','business_line':'软件'}})
        for account,content in [(a,'=危险公式'),(a,'需要软件'),(b,'另一账号')]:
            self.request('/api/records/source',{'record':{'account_id':account['id'],'content_text':content,'source_type':'主动咨询记录','collection_basis':'测试'}})
        status,page=self.request('/api/records-page/source?limit=1&account_id='+a['id']);self.assertEqual(status,200);self.assertEqual(page['total'],2)
        self.assertEqual(self.request('/api/record?id='+page['items'][0]['id'])[0],200)
        status,result=self.request('/api/export/stream',{'kind':'source','password':'http-password-test','account_id':a['id']});self.assertEqual(status,200)
        rows=list(csv.DictReader(io.StringIO(result.decode('utf-8-sig'))));self.assertEqual(len(rows),2)
        self.assertTrue(any(r['content_text'].startswith("'=") for r in rows));self.assertTrue(all(r['account_id']==a['id'] for r in rows))
        self.assertEqual(self.request('/api/export/stream',{'kind':'source','password':'bad'})[0],403)
        self.request('/api/records/cost',{'record':{'account_id':a['id'],'category':'模型','amount':0,'currency':'CNY','occurred_at':'2026-10-30T00:00:00Z','evidence':'实际免费账单'}})
        _,body=self.request('/api/export/stream',{'kind':'cost','password':'http-password-test'})
        self.assertEqual(list(csv.DictReader(io.StringIO(body.decode('utf-8-sig'))))[0]['amount'],'0.0')
    def test_stream_logout_is_incomplete_not_a_successful_partial_download(self):
        self.setup_owner();_,a=self.request('/api/records/account',{'record':{'name':'甲','platform':'B站','business_line':'软件'}})
        self.request('/api/records/source',{'record':{'account_id':a['id'],'content_text':'软件','source_type':'主动咨询记录','collection_basis':'测试'}})
        original=self.server.service.records.iter_all;calls=0
        def interrupted(*args,**kwargs):
            nonlocal calls
            calls+=1
            yield from original(*args,**kwargs)
            if calls==2:
                with self.server.auth_lock:self.server.sessions.clear()
        with patch.object(self.server.service.records,'iter_all',side_effect=interrupted):
            with self.assertRaises(http.client.IncompleteRead):self.request('/api/export/stream',{'kind':'source','password':'http-password-test'})

    def test_export_completion_waits_for_audit_commit_and_closed_read_snapshot(self):
        self.setup_owner();_,account=self.request('/api/records/account',{'record':{'name':'导出收尾测试','platform':'B站','business_line':'软件'}})
        self.request('/api/records/source',{'record':{'account_id':account['id'],'content_text':'纯合成导出资料','source_type':'主动咨询记录','collection_basis':'测试'}})
        store=self.server.service.store;original=store.log;entered=threading.Event();release=threading.Event();finished=threading.Event();results=[]
        def delayed(actor,action,*args,**kwargs):
            if action=='export.completed':
                entered.set()
                if not release.wait(10):raise AssertionError('Audit fixture was not released')
            return original(actor,action,*args,**kwargs)
        def download():
            try:results.append(self.request('/api/export/stream',{'kind':'source','password':'http-password-test'}))
            except Exception as exc:results.append(exc)
            finally:finished.set()
        with patch.object(store,'log',side_effect=delayed):
            worker=threading.Thread(target=download);worker.start()
            try:
                self.assertTrue(entered.wait(10))
                self.assertFalse(finished.wait(.2),'HTTP completion preceded the durable audit')
            finally:release.set();worker.join(15)
        self.assertFalse(worker.is_alive());self.assertEqual(results[0][0],200)
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='export.completed'").fetchone()[0],1)

    def test_export_audit_failure_has_no_successful_http_terminator(self):
        self.setup_owner();store=self.server.service.store;original=store.log
        def reject(actor,action,*args,**kwargs):
            if action=='export.completed':raise OSError('synthetic audit failure')
            return original(actor,action,*args,**kwargs)
        with patch.object(store,'log',side_effect=reject):
            with self.assertRaises(http.client.IncompleteRead):self.request('/api/export/stream',{'kind':'account','password':'http-password-test'})


if __name__=='__main__':unittest.main()
