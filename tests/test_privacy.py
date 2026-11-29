import csv
import datetime as dt
import http.client
import io
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from app.store import Store
from app.service import Service
from app.server import LocalServer
from app.privacy import public_record
from tests import mfa_client


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'privacy-owner-password'})
        self.a=self.svc.save(self.owner,'account',{'name':'甲账号','platform':'B站','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'乙账号','platform':'抖音','business_line':'软件'})
        self.staff=self.svc.create_user({'name':'staff','password':'privacy-staff-password','role':'客服','accounts':[self.a['id']]},self.owner)
        self.knowledge=self.svc.create_user({'name':'knowledge','password':'privacy-staff-password','role':'知识管理员','accounts':[self.a['id']]},self.owner)
        self.auditor=self.svc.create_user({'name':'auditor','password':'privacy-staff-password','role':'审计只读','accounts':[self.a['id']]},self.owner)
        self.customer=self.svc.save(self.owner,'customer',{'account_id':self.a['id'],'name':'合成客户','identity':'official-subject',
            'need':'想咨询软件，回电13812345678，邮件alice@example.test','contact':'13812345678','contact_basis':'客户主动提供用于安排服务','stage':'待跟进','owner':'staff'})
        self.server=LocalServer(self.svc);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.sessions={}
        self.login('owner','privacy-owner-password');self.login('staff','privacy-staff-password');self.login('auditor','privacy-staff-password');self.login('knowledge','privacy-staff-password')
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def call(self,path,data=None,as_user='owner'):
        session=self.sessions.setdefault(as_user,{});conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        data=mfa_client.prepare(self.server,path,data,session)
        headers={'Origin':self.server.origin,'Content-Type':'application/json','Cookie':session.get('cookie',''),'X-CSRF':session.get('csrf','')}
        conn.request('POST' if data is not None else 'GET',path,json.dumps(data).encode() if data is not None else None,headers)
        response=conn.getresponse();status=response.status;cookie=response.getheader('Set-Cookie');raw=response.read();conn.close()
        try:body=json.loads(raw)
        except ValueError:body=raw
        if cookie:session['cookie']=cookie.split(';')[0]
        if isinstance(body,dict) and 'csrf' in body:session['csrf']=body['csrf']
        if status==200 and path=='/api/login':body=mfa_client.complete_login(self.server,session,body,data['password'])
        return status,body
    def login(self,name,password):return self.call('/api/login',{'name':name,'password':password},name)
    def grant(self,enabled=True,active=True,role='客服'):
        return self.call('/api/user-access',{'id':self.staff['id'],'role':role,'active':active,'accounts':[self.a['id']],
                'contact_access':enabled,'password':'privacy-owner-password'})
    def test_normal_crud_paging_and_exports_do_not_contain_original_contact(self):
        for path in ('/api/records/customer','/api/records-page/customer','/api/record?id='+self.customer['id']):
            for role in ('owner','staff','auditor'):
                status,result=self.call(path,as_user=role);self.assertEqual(status,200)
                text=json.dumps(result);self.assertNotIn('13812345678',text);self.assertNotIn('alice@example.test',text)
        for path in ('/api/export','/api/export/stream'):
            status,result=self.call(path,{'kind':'customer','password':'privacy-owner-password'});self.assertEqual(status,200)
            text=result['csv'] if isinstance(result,dict) else result.decode('utf-8-sig')
            self.assertNotIn('13812345678',text);self.assertNotIn('alice@example.test',text)
        self.assertEqual(self.store.get(self.customer['id'])['contact'],'13812345678')
    def test_reveal_requires_grant_reauthentication_purpose_scope_and_live_permission(self):
        payload={'id':self.customer['id'],'password':'privacy-staff-password','reason':'为本次已同意的服务安排核实联系人'}
        self.assertEqual(self.call('/api/sensitive/view',payload,'staff')[0],403)
        self.assertEqual(self.grant()[0],200);self.assertEqual(self.call('/api/me',as_user='staff')[0],403)
        self.login('staff','privacy-staff-password');status,result=self.call('/api/sensitive/view',payload,'staff')
        self.assertEqual(status,200);self.assertEqual(result['fields']['contact'],'13812345678');self.assertEqual(result['display_seconds'],60)
        self.assertEqual(self.call('/api/sensitive/view',dict(payload,reason='短'),'staff')[0],400)
        self.assertEqual(self.call('/api/sensitive/view',dict(payload,password='wrong'),'staff')[0],403)
        outside=self.svc.save(self.owner,'customer',{'account_id':self.b['id'],'name':'另一账号','need':'软件','stage':'待跟进','owner':'owner','contact':'13912345678','contact_basis':'测试主动提供'})
        self.assertEqual(self.call('/api/sensitive/view',dict(payload,id=outside['id']),'staff')[0],403)
        with self.store.connect() as db:
            log=db.execute("SELECT * FROM audit WHERE action='sensitive.viewed'").fetchone();self.assertEqual(log['account_id'],self.a['id']);self.assertNotIn('13812345678',log['detail'])
        self.grant(False);self.assertEqual(self.call('/api/sensitive/view',payload,'staff')[0],403)
        self.login('staff','privacy-staff-password');self.assertEqual(self.call('/api/sensitive/view',payload,'staff')[0],403)
    def test_edit_preserves_hidden_values_and_contact_changes_require_explicit_mode(self):
        visible=self.call('/api/record?id='+self.customer['id'])[1]
        status,_=self.call('/api/records/customer',{'id':visible['id'],'version':visible['version'],'record':dict(visible,stage='咨询中')})
        self.assertEqual(status,200);stored=self.store.get(visible['id']);self.assertEqual(stored['contact'],'13812345678');self.assertIn('alice@example.test',stored['need'])
        changed=dict(stored,contact_action='set',contact='wx-private-subject',contact_basis='客户本次自愿补充')
        result=self.svc.save(self.owner,'customer',changed,stored['id'],stored['version']);self.assertEqual(result['contact'],'wx-private-subject')
        self.assertNotIn('wx-private-subject',json.dumps(self.call('/api/record?id='+result['id'])[1]))
        cleared=self.svc.save(self.owner,'customer',dict(result,contact_action='clear'),result['id'],result['version']);self.assertEqual(cleared['contact'],'')
    def test_default_search_cannot_match_hidden_contacts_but_explicit_owner_export_can(self):
        for query in ('13812345678','alice@example.test'):
            result=self.svc.records.page(self.owner,'customer',query=query);self.assertEqual(result['items'],[]);self.assertFalse(result['has_more'])
            self.assertEqual(self.call('/api/records/customer?q='+query)[1],[])
        data={'kind':'customer','password':'privacy-owner-password','include_sensitive':True,'q':'13812345678'}
        self.assertEqual(self.call('/api/export/stream',data)[0],400)
        status,body=self.call('/api/export/stream',dict(data,reason='为客户本次已经同意的服务安排导出必要资料'))
        self.assertEqual(status,200);rows=list(csv.DictReader(io.StringIO(body.decode('utf-8-sig'))));self.assertEqual(rows[0]['contact'],'13812345678')
        self.assertEqual(self.call('/api/export/stream',dict(data,password='privacy-staff-password',reason='测试未授权导出完整联系信息'),'staff')[0],403)
    def test_knowledge_role_cannot_read_customer_and_audit_history_stays_redacted(self):
        for path in ('/api/records/customer','/api/records-page/source','/api/record?id='+self.customer['id'],'/api/stats','/api/analytics'):
            self.assertEqual(self.call(path,as_user='knowledge')[0],403,path)
        future=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=10)).isoformat()
        doc=self.svc.save(self.owner,'knowledge',{'account_id':self.a['id'],'title':'知识','business_line':'软件','source':'经审核手册','content':'PRIVATE_BODY_CONTACT 13812345678','valid_until':future})
        self.svc.action(self.owner,'publish',doc['id']);status,history=self.call('/api/knowledge/history?id='+doc['id'],as_user='auditor')
        self.assertEqual(status,403);self.assertNotIn('PRIVATE_BODY_CONTACT',json.dumps(history))
        self.assertEqual(self.call('/api/knowledge/search',{'account_id':self.a['id'],'question':'知识'},'auditor')[0],403)
    def test_audit_scope_and_restore_cannot_revive_old_contact_grant(self):
        self.grant();backup=self.store.backup();self.grant(False)
        self.svc.backups.restore(self.owner,backup,'privacy-owner-password');self.assertFalse(self.svc.access.can_reveal(self.svc.current_user(self.staff['id'])))
        self.assertEqual(self.call('/api/audit',as_user='auditor')[0],403)
        self.login('auditor','privacy-staff-password')
        self.store.log(self.owner,'test.account_a',self.customer['id'],'合成日志')
        self.store.log(self.owner,'test.account_b','',account_id=self.b['id'])
        status,logs=self.call('/api/audit',as_user='auditor');self.assertEqual(status,200)
        self.assertTrue(all(row['account_id']==self.a['id'] for row in logs));self.assertTrue(any(row['action']=='test.account_a' for row in logs))
    def test_disabled_member_can_be_reactivated_without_reviving_old_sessions(self):
        self.assertEqual(self.grant(False,False)[0],200);self.assertEqual(self.call('/api/me',as_user='staff')[0],403)
        self.assertEqual(self.grant(False,True,'运营')[0],200);self.assertEqual(self.call('/api/me',as_user='staff')[0],403)
        self.assertEqual(self.login('staff','privacy-staff-password')[0],200);self.assertEqual(self.call('/api/me',as_user='staff')[1]['user']['role'],'运营')
    def test_member_creation_cannot_bypass_owner_reauthentication_with_a_new_owner(self):
        data={'name':'new-owner','password':'new-user-password','role':'所有者','accounts':[self.a['id']]}
        self.assertEqual(self.call('/api/users',data)[0],403)
        self.assertEqual(self.call('/api/users',dict(data,owner_password='privacy-owner-password'))[0],400)
    def test_model_input_minimises_contacts_and_public_approved_hotline_is_retained(self):
        from app.analysis import ai_extract
        source={'content_text':'想咨询软件安装，13812345678，alice@example.test'}
        with patch('app.analysis.model_call',return_value={'evidence_quote':'想咨询软件安装','summary':'安装咨询'}) as call:
            ai_extract(self.store,source,{})
            self.assertNotIn('13812345678',json.dumps(call.call_args.args[1:]));self.assertNotIn('alice@example.test',json.dumps(call.call_args.args[1:]))
        draft={'id':'fixture','kind':'draft','text':'客户13987654321可拨打公开热线13812345678','knowledge_refs':[{'quote':'公开热线13812345678'}]}
        result=public_record(draft);self.assertIn('13812345678',result['text']);self.assertNotIn('13987654321',result['text'])
    def test_sensitive_reauthentication_is_rate_limited_and_non_text_password_is_rejected(self):
        for _ in range(5):
            with self.assertRaises(PermissionError):self.svc.access.reauthenticate(self.owner,'wrong-password')
        with self.assertRaisesRegex(ValueError,'5分钟'):self.svc.access.reauthenticate(self.owner,'privacy-owner-password')
        from app.security import password_verify,password_hash
        self.assertFalse(password_verify(['x']*20,password_hash('valid-test-password')))
    def test_masked_draft_text_cannot_be_silently_approved_for_delivery(self):
        conv=self.svc.save(self.owner,'conversation',{'account_id':self.a['id'],'identity':'official-subject','name':'合成客户','question':'软件咨询','basis':'合成测试'})
        draft=self.store.put('draft',{'name':'合成草稿','conversation_id':conv['id'],'text':'请核对您提供的13812345678','knowledge_refs':[],
            'control_version':conv['control_version'],'status':'待人工审核'},self.a['id'])
        visible=self.call('/api/record?id='+draft['id'])[1]
        status,_=self.call('/api/action',{'name':'approve_draft','id':draft['id'],'data':{'text':visible['text'],'reason':'核对当前回复内容'}})
        self.assertEqual(status,400);self.assertEqual(self.store.get(draft['id'])['status'],'待人工审核')
        status,_=self.call('/api/action',{'name':'approve_draft','id':draft['id'],'data':{'text':'已记录您的服务需求，请等候人工安排','reason':'删除不必要联系片段后审核'}})
        self.assertEqual(status,200)
