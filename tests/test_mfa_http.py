import http.client
import json
import tempfile
import threading
import unittest
import pyotp
from app.store import Store
from app.service import Service
from app.server import LocalServer


class MFAGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.svc=Service(Store(self.tmp.name));self.server=LocalServer(self.svc)
        self.stamp=1900000000;self.svc.mfa.clock=lambda:self.stamp;self.server.auth.clock=lambda:self.stamp
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.session={}
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def call(self,path,data=None,session=None,headers=None):
        target=self.session if session is None else session
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        conn.request('POST' if data is not None else 'GET',path,json.dumps(data).encode() if data is not None else None,
            {'Origin':self.server.origin,'Content-Type':'application/json','Cookie':target.get('cookie',''),'X-CSRF':target.get('csrf',''),**(headers or {})})
        response=conn.getresponse();status=response.status;cookie=response.getheader('Set-Cookie');body=json.loads(response.read());conn.close()
        if cookie:target['cookie']=cookie.split(';')[0]
        if isinstance(body,dict) and 'csrf' in body:target['csrf']=body['csrf']
        return status,body
    def password_setup(self):
        return self.call('/api/setup',{'name':'owner','password':'mfa-http-owner-password'},{}, {'X-Launch-Key':self.server.launch_key})
    def setup(self):
        status,result=self.call('/api/setup',{'name':'owner','password':'mfa-http-owner-password'},headers={'X-Launch-Key':self.server.launch_key})
        self.assertEqual(status,200);self.assertEqual(result['phase'],'enroll');return result
    def enroll(self):
        status,info=self.call('/api/mfa/enroll/start',{});self.assertEqual(status,200)
        self.secret=info['secret'];status,result=self.call('/api/mfa/enroll/confirm',{'code':pyotp.TOTP(self.secret).at(self.stamp)})
        self.assertEqual(status,200);self.codes=result['codes'];return result
    def full(self):
        self.setup();self.enroll();self.assertEqual(self.call('/api/mfa/ack',{'saved':True})[0],200)
    def code(self):self.stamp+=30;return pyotp.TOTP(self.secret).at(self.stamp)
    def test_password_only_and_codes_ack_sessions_cannot_access_business_or_spoof_phase(self):
        created=self.setup();self.assertNotIn('accounts',created['user']);old=dict(self.session)
        for path in ('/api/me','/api/records/account','/api/stats','/api/openapi.json','/api/backups','/api/events'):
            self.assertEqual(self.call(path)[0],403,path)
        self.assertEqual(self.call('/api/mfa/ack',{'saved':True,'phase':'full'})[0],403)
        self.assertEqual(self.call('/api/records/source',{'record':{},'phase':'full'})[0],403)
        self.enroll();self.assertEqual(self.call('/api/stats',session=old)[0],403);self.assertEqual(self.call('/api/stats')[0],403)
        self.assertEqual(self.call('/api/mfa/ack',{'saved':False})[0],403)
        self.assertEqual(self.call('/api/mfa/ack',{'saved':True})[0],200);self.assertEqual(self.call('/api/me')[0],200)
        self.assertNotIn('codes',self.call('/api/mfa/status')[1]);self.assertNotIn('secret',self.call('/api/mfa/status')[1])
    def test_totp_login_rotates_csrf_and_rejects_replayed_code(self):
        self.full();full=dict(self.session);self.call('/api/logout',{})
        status,login=self.call('/api/login',{'name':'owner','password':'mfa-http-owner-password'});self.assertEqual(login['phase'],'verify')
        self.assertEqual(self.call('/api/mfa/enroll/start',{})[0],403)
        self.assertEqual(self.call('/api/mfa/verify',{'code':pyotp.TOTP(self.secret).at(self.stamp)})[0],403)
        partial=dict(self.session);self.assertEqual(self.call('/api/mfa/verify',{'code':self.code()})[0],200)
        self.assertNotEqual(partial['cookie'],self.session['cookie']);self.assertNotEqual(partial['csrf'],self.session['csrf'])
        self.assertEqual(self.call('/api/stats',session=partial)[0],403);self.assertEqual(self.call('/api/stats',session=full)[0],403)
        self.assertEqual(self.call('/api/stats')[0],200)
    def test_expired_partial_idle_absolute_and_ack_does_not_refresh_factor_age(self):
        self.setup();self.stamp+=301;self.assertEqual(self.call('/api/mfa/enroll/start',{})[0],403)
        self.call('/api/login',{'name':'owner','password':'mfa-http-owner-password'});self.enroll();verified=self.stamp;self.stamp+=299
        self.assertEqual(self.call('/api/mfa/ack',{'saved':True})[0],200)
        token=self.session['cookie'].split('=',1)[1];self.assertEqual(self.server.sessions[token]['mfa_verified_at'],verified)
        self.stamp+=1801;self.assertEqual(self.call('/api/stats')[0],403)
        self.call('/api/login',{'name':'owner','password':'mfa-http-owner-password'});self.call('/api/mfa/verify',{'code':self.code()})
        token=self.session['cookie'].split('=',1)[1];self.server.sessions[token]['absolute_expires']=self.stamp+1;self.stamp+=2
        self.assertEqual(self.call('/api/stats')[0],403)
    def test_sensitive_operation_checks_password_and_recent_factor_before_effect(self):
        self.full();payload={'business':{'name':'protected-setting'}}
        status,challenge=self.call('/api/settings',payload);self.assertEqual(status,428);self.assertTrue(challenge['need_password'])
        self.assertNotEqual(self.svc.store.setting('business')['name'],'protected-setting')
        self.assertEqual(self.call('/api/settings',payload|{'reauth_password':'wrong'})[0],403)
        self.assertEqual(self.call('/api/settings',payload|{'reauth_password':'mfa-http-owner-password'})[0],200)
        self.stamp+=301
        status,challenge=self.call('/api/settings',payload|{'reauth_password':'mfa-http-owner-password'});self.assertEqual(status,428);self.assertTrue(challenge['need_code'])
        self.assertEqual(self.call('/api/settings',payload|{'reauth_password':'mfa-http-owner-password','mfa_code':self.code()})[0],200)
        self.assertEqual(self.call('/api/settings',payload|{'reauth_password':'mfa-http-owner-password'},headers={'X-CSRF':'wrong'})[0],403)
    def test_recovery_login_never_grants_business_before_new_factor_and_old_sessions_fail(self):
        self.full();old_full=dict(self.session);old_secret=self.secret
        self.call('/api/login',{'name':'owner','password':'mfa-http-owner-password'})
        status,result=self.call('/api/mfa/verify',{'recovery_code':self.codes[0]});self.assertEqual(result['phase'],'recover_enroll')
        self.assertEqual(self.call('/api/stats')[0],403);self.assertEqual(self.call('/api/stats',session=old_full)[0],403)
        self.enroll();self.assertNotEqual(self.secret,old_secret);self.call('/api/mfa/ack',{'saved':True});self.assertEqual(self.call('/api/stats')[0],200)
    def test_management_requires_new_totp_even_when_recent_and_cannot_reset_owner(self):
        self.full();old=dict(self.session);status,challenge=self.call('/api/mfa/recovery-codes',{'reauth_password':'mfa-http-owner-password'})
        self.assertEqual(status,428);self.assertTrue(challenge['need_code'])
        self.assertEqual(self.call('/api/mfa/recovery-codes',{'reauth_password':'mfa-http-owner-password','mfa_code':pyotp.TOTP(self.secret).at(self.stamp)})[0],403)
        status,result=self.call('/api/mfa/recovery-codes',{'reauth_password':'mfa-http-owner-password','mfa_code':self.code()});self.assertEqual(result['phase'],'codes_ack')
        self.assertEqual(self.call('/api/stats',session=old)[0],403);self.call('/api/mfa/ack',{'saved':True})
        owner=self.svc.users()[0]
        payload={'id':owner['id'],'new_password':'new-owner-password','reason':'尝试不允许的所有者重置','reauth_password':'mfa-http-owner-password','mfa_code':self.code()}
        self.assertEqual(self.call('/api/mfa/member-reset',payload)[0],403)
    def test_replacement_does_not_change_old_factor_until_confirmed_then_revokes_other_sessions(self):
        self.full();first=dict(self.session);old_secret=self.secret
        self.call('/api/login',{'name':'owner','password':'mfa-http-owner-password'});self.call('/api/mfa/verify',{'code':self.code()})
        status,result=self.call('/api/mfa/replace',{'reauth_password':'mfa-http-owner-password','mfa_code':self.code()})
        self.assertEqual(status,200);self.assertEqual(result['phase'],'replace_enroll')
        self.assertEqual(self.call('/api/stats')[0],403);self.assertEqual(self.call('/api/stats',session=first)[0],200)
        self.enroll();self.assertNotEqual(self.secret,old_secret);self.assertEqual(self.call('/api/stats',session=first)[0],403)
        self.call('/api/mfa/ack',{'saved':True});self.assertEqual(self.call('/api/stats')[0],200)
    def test_owner_resets_both_staff_factors_and_old_password_or_partial_cookie_cannot_enroll(self):
        self.full();owner=dict(self.session)
        target=self.svc.create_user({'name':'staff','password':'mfa-staff-old-password','role':'客服'},self.svc.current_user(self.svc.users()[0]['id']))
        staff={};self.call('/api/login',{'name':'staff','password':'mfa-staff-old-password'},session=staff)
        payload={'id':target['id'],'new_password':'mfa-staff-new-password','reason':'已核对成员身份并重置两种登录凭据','reauth_password':'mfa-http-owner-password','mfa_code':self.code()}
        self.assertEqual(self.call('/api/mfa/member-reset',payload,session=owner)[0],200)
        self.assertEqual(self.call('/api/mfa/enroll/start',{},session=staff)[0],403)
        self.assertEqual(self.call('/api/login',{'name':'staff','password':'mfa-staff-old-password'},session=staff)[0],403)
        status,login=self.call('/api/login',{'name':'staff','password':'mfa-staff-new-password'},session=staff)
        self.assertEqual(status,200);self.assertEqual(login['phase'],'enroll')
