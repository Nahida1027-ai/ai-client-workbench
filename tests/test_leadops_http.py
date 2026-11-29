import http.client
import threading
import unittest
from app.server import LocalServer
from tests import test_leadops as fixture,test_privacy as client


class LeadOperationHTTPTests(unittest.TestCase):
    password=fixture.LeadOperationTests.password
    member=fixture.LeadOperationTests.member
    lead=fixture.LeadOperationTests.lead
    body=fixture.LeadOperationTests.body
    current=fixture.LeadOperationTests.current
    access=fixture.LeadOperationTests.access
    call=client.PrivacyTests.call
    login=client.PrivacyTests.login
    def setUp(self):
        fixture.LeadOperationTests.setUp(self)
        self.server=LocalServer(self.svc);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.sessions={}
        for name in ('owner','operator','care'):self.login(name,self.password)
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def test_full_mfa_password_stepup_csrf_role_and_atomic_batch(self):
        a=self.lead('甲');b=self.lead('乙');body=self.body([a,b],owner_id=self.care['id'])
        self.assertEqual(self.call('/api/leads/bulk',dict(body,reauth_password=''),as_user='operator')[0],428)
        clock=self.server.auth.clock;self.server.auth.clock=lambda:clock()+600
        try:
            status,challenge=self.call('/api/leads/bulk',body,as_user='operator');self.assertEqual(status,428);self.assertTrue(challenge['need_code'])
        finally:self.server.auth.clock=clock
        self.assertEqual(self.call('/api/leads/bulk',dict(body,reauth_password='wrong'),as_user='operator')[0],403)
        self.assertEqual(self.call('/api/leads/bulk',body,as_user='care')[0],403)
        csrf=self.sessions['operator']['csrf'];self.sessions['operator']['csrf']='invalid'
        try:self.assertEqual(self.call('/api/leads/bulk',body,as_user='operator')[0],403)
        finally:self.sessions['operator']['csrf']=csrf
        self.assertEqual(self.current(a)['version'],1);self.assertEqual(self.current(b)['version'],1)
        status,result=self.call('/api/leads/bulk',body,as_user='operator');self.assertEqual(status,200);self.assertEqual(result['changed'],2)
        self.assertTrue(self.call('/api/leads/bulk',body,as_user='operator')[1]['replayed'])
        self.assertEqual(self.current(a)['owner_id'],self.care['id'])
    def test_candidates_all_scopes_rechecked_and_revoked_member_cannot_replay(self):
        params='/api/leads/assignees?account_id='+self.a['id']+'&account_id='+self.b['id']
        self.assertEqual(self.call(params,as_user='operator')[0],403);self.assertEqual(self.call(params,as_user='care')[0],403)
        status,result=self.call(params);self.assertEqual(status,200);self.assertEqual([r['id'] for r in result],[self.owner['id']])
        lead=self.lead();request=self.body([lead],owner_id=self.care['id']);self.assertEqual(self.call('/api/leads/bulk',request,as_user='operator')[0],200)
        self.access(self.ops,accounts=[]);self.login('operator',self.password)
        self.assertEqual(self.call('/api/leads/bulk',request,as_user='operator')[0],403)
        self.assertEqual(self.current(lead)['version'],2)
    def test_password_only_session_cannot_access_bulk_or_candidates_and_script_is_served(self):
        # Direct password login deliberately omits the test client's MFA completion.
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        import json
        connection.request('POST','/api/login',json.dumps({'name':'owner','password':self.password}),{'Origin':self.server.origin,'Content-Type':'application/json'})
        response=connection.getresponse();cookie=response.getheader('Set-Cookie').split(';')[0];body=json.loads(response.read());self.assertEqual(body['phase'],'verify')
        for path,payload in (('/api/leads/assignees?account_id='+self.a['id'],None),('/api/leads/bulk',self.body([self.lead()],owner_id=self.care['id']))):
            connection.request('POST' if payload else 'GET',path,json.dumps(payload) if payload else None,{'Origin':self.server.origin,'Content-Type':'application/json','Cookie':cookie,'X-CSRF':body['csrf']})
            response=connection.getresponse();response.read();self.assertEqual(response.status,403)
        connection.request('GET','/leadops.js');response=connection.getresponse();script=response.read().decode();self.assertEqual(response.status,200);self.assertIn('leadSelection',script)
        connection.close()
