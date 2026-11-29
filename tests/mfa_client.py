"""Test-only authenticator fixture. Uses the real HTTP enrollment and OTP routes.

The clock is advanced locally to avoid waiting 30 seconds between fixture logins.
There is no HTTP bypass or product switch to disable MFA.
"""
import http.client
import json
import time
import pyotp
from app.auth_gateway import PASSWORD_FIELDS
from app.security import unprotect


def prepare(server,path,data,session):
    if data is None:return None
    if server.auth.sensitive(path,data) and path not in PASSWORD_FIELDS and 'reauth_password' not in data and session.get('password'):
        return dict(data,reauth_password=session['password'])
    return data


def complete_login(server,session,body,password):
    session['password']=password
    def send(path,data):
        conn=http.client.HTTPConnection('127.0.0.1',server.server_port)
        conn.request('POST',path,json.dumps(data),{'Origin':server.origin,'Content-Type':'application/json','Cookie':session['cookie'],'X-CSRF':session['csrf']})
        response=conn.getresponse();status=response.status;cookie=response.getheader('Set-Cookie');result=json.loads(response.read());conn.close()
        if cookie:session['cookie']=cookie.split(';')[0]
        if 'csrf' in result:session['csrf']=result['csrf']
        if status!=200:raise AssertionError('MFA fixture failed at '+path+': '+str(status)+' '+result.get('error',''))
        return result
    credential=server.service.mfa.credential(body['user']['id'])
    counter=max(int(time.time()//30),credential['last_step']+1)
    server.service.mfa.clock=lambda:counter*30
    if body['phase']=='enroll':
        binding=send('/api/mfa/enroll/start',{});secret=binding['secret']
        send('/api/mfa/enroll/confirm',{'code':pyotp.TOTP(secret).at(counter*30)})
        result=send('/api/mfa/ack',{'saved':True})
    elif body['phase']=='verify':
        secret=unprotect(credential['secret'])
        result=send('/api/mfa/verify',{'code':pyotp.TOTP(secret).at(counter*30)})
    else:raise AssertionError('Unexpected fixture login phase '+body['phase'])
    return result
