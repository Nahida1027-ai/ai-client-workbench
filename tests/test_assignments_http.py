import json
import threading
import unittest
from app.server import LocalServer
from tests import test_assignments as fixture,test_privacy as client


class AssignmentHTTPTests(unittest.TestCase):
    password=fixture.AssignmentTests.password
    member=fixture.AssignmentTests.member
    conv=fixture.AssignmentTests.conv
    assignment=fixture.AssignmentTests.assignment
    call=client.PrivacyTests.call
    login=client.PrivacyTests.login
    def setUp(self):
        fixture.AssignmentTests.setUp(self)
        self.server=LocalServer(self.svc);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.sessions={}
        for name in ('owner','care','other','operator'):self.login(name,self.password)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def body(self,conv,target):
        current=self.svc.get(self.owner,conv['id'])
        with self.store.connect() as db:info=self.svc.assignments.info(current,db)
        return dict(conversation_id=conv['id'],conversation_version=current['version'],assignment_version=info['revision'],
          assignee_id=target['id'],reason='合成HTTP界面会话权限验证',reauth_password=self.password)
    def test_operator_assignment_mfa_password_cas_and_immediate_http_revocation(self):
        conv=self.conv();body=self.body(conv,self.care)
        self.assertEqual(self.call('/api/conversations/assign',dict(body,reauth_password=''),as_user='operator')[0],428)
        clock=self.server.auth.clock;self.server.auth.clock=lambda:clock()+600
        try:
            status,challenge=self.call('/api/conversations/assign',body,as_user='operator');self.assertEqual(status,428);self.assertTrue(challenge['need_code'])
        finally:self.server.auth.clock=clock
        self.assertEqual(self.call('/api/conversations/assign',dict(body,reauth_password='wrong'),as_user='operator')[0],403)
        status,assigned=self.call('/api/conversations/assign',body,as_user='operator');self.assertEqual(status,200)
        self.assertEqual(assigned['assignment']['assignee_id'],self.care['id'])
        self.assertEqual(self.call('/api/conversations/assign',body,as_user='operator')[0],400)
        self.assertEqual(self.call('/api/record?id='+conv['id'],as_user='care')[0],200)
        self.assertEqual(self.call('/api/record?id='+conv['id'],as_user='other')[0],403)
        self.assertEqual(self.call('/api/conversations/assign',self.body(conv,self.other),as_user='care')[0],403)
        self.assertEqual(self.call('/api/conversations/assign',self.body(conv,self.other),as_user='operator')[0],200)
        self.assertEqual(self.call('/api/record?id='+conv['id'],as_user='care')[0],403)
        self.assertEqual(self.call('/api/record?id='+conv['id'],as_user='other')[0],200)
    def test_direct_legacy_and_paged_api_do_not_expose_unassigned_or_other_conversations(self):
        hidden=self.assignment(self.conv('应当隐藏的会话'),self.other);own=self.assignment(self.conv('当前客服的会话'),self.care)
        draft=self.svc.create_draft(self.owner,hidden)
        for path in ('/api/records/conversation','/api/records-page/conversation','/api/records/draft','/api/records-page/draft'):
            status,body=self.call(path,as_user='care');self.assertEqual(status,200)
            text=json.dumps(body,ensure_ascii=False);self.assertNotIn(hidden['name'],text);self.assertNotIn(hidden['id'],text)
        for path in ('/api/record?id='+draft['id'],'/api/conversations/assignment-history?conversation_id='+hidden['id'],
                     '/api/conversations/assignees?account_id='+self.a['id']):
            self.assertEqual(self.call(path,as_user='care')[0],403)
        self.assertEqual(self.call('/api/record?id='+own['id'],as_user='care')[0],200)
    def test_new_assignment_routes_still_require_full_mfa_and_csrf(self):
        self.assertEqual(self.call('/assignments.js')[0],200)
        conv=self.conv();body=self.body(conv,self.care)
        full=dict(self.sessions['owner'])
        self.assertEqual(self.call('/api/login',{'name':'owner','password':self.password},as_user='partial')[0],200)
        # This legitimate fixture login is full; remove CSRF to test the shared gateway.
        self.sessions['partial']['csrf']='invalid'
        self.assertEqual(self.call('/api/conversations/assign',body,as_user='partial')[0],403)
        import http.client
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        connection.request('POST','/api/login',json.dumps({'name':'owner','password':self.password}),
          {'Origin':self.server.origin,'Content-Type':'application/json'})
        response=connection.getresponse();partial=json.loads(response.read());cookie=response.getheader('Set-Cookie').split(';')[0];connection.close()
        self.assertEqual(partial['phase'],'verify')
        self.sessions['partial']={'cookie':cookie,'csrf':partial['csrf'],'password':self.password}
        for path in ('/api/conversations/assignees?account_id='+self.a['id'],'/api/conversations/assignment-history?conversation_id='+conv['id']):
            self.assertEqual(self.call(path,as_user='partial')[0],403)
        self.assertEqual(self.call('/api/conversations/assign',body,as_user='partial')[0],403)
        self.sessions['owner']=full
