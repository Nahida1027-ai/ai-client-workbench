"""Mandatory member MFA and session lifecycle for every exposed HTTP operation."""
import secrets
import time
from urllib.parse import urlparse
from .mfa import MFARequired,PARTIAL_SECONDS,RECENT_SECONDS,IDLE_SECONDS,ABSOLUTE_SECONDS

PARTIAL_PATHS={'/api/logout','/api/mfa/status','/api/mfa/verify','/api/mfa/enroll/start','/api/mfa/enroll/confirm','/api/mfa/ack'}
PASSWORD_FIELDS={'/api/backup-plan':'password','/api/backup-plan/check':'password','/api/users':'owner_password','/api/user-access':'password','/api/password':'old_password',
 '/api/sensitive/view':'password','/api/system-tasks':'password','/api/backup':'password','/api/backups/restore':'password','/api/backups/restore-stream':'password',
 '/api/export':'password','/api/export/stream':'password','/api/cleanup-account':'password','/api/events/retry':'password'}
SENSITIVE=set(PASSWORD_FIELDS)|{'/api/settings','/api/retention','/api/oauth/start','/api/oauth/finish','/api/oauth/refresh','/api/oauth/webhook-config',
 '/api/autocare/mode','/api/autocare/enable-conversation','/api/permissions/revoke','/api/knowledge/restore',
 '/api/mfa/recovery-codes','/api/mfa/replace','/api/mfa/member-reset','/api/conversations/assign','/api/leads/bulk',
 '/api/scoring-policy','/api/scoring-policy/publish','/api/scoring-policy/restore','/api/scoring-policy/regrade'}


class AuthGateway:
    def __init__(self,server):self.server=server;self.core=server.service;self.clock=time.time
    def issue(self,user,phase,epoch,old_token='',codes=None,verified_at=None):
        stamp=self.clock();partial=phase!='full';token=secrets.token_urlsafe(32)
        session={'user_id':user['id'],'csrf':secrets.token_urlsafe(32),'phase':phase,'auth_epoch':epoch,
             'expires':stamp+(PARTIAL_SECONDS if partial else IDLE_SECONDS),
             'absolute_expires':stamp+(PARTIAL_SECONDS if partial else ABSOLUTE_SECONDS),
             'mfa_verified_at':verified_at if verified_at is not None else (stamp if phase in ('full','codes_ack','replace_enroll') else 0)}
        if codes is not None:session['codes']=codes
        with self.server.auth_lock:
            if old_token:self.server.sessions.pop(old_token,None)
            self.server.sessions[token]=session
        return token,session
    def password_session(self,user):
        record=self.core.mfa.credential(user['id'])
        return self.issue(user,'enroll' if record['state']=='unenrolled' else 'verify',record['epoch'])
    def response(self,handler,user,token,session):
        visible=user if session['phase']=='full' else {key:user[key] for key in ('id','name','role')}
        value={'user':visible,'csrf':session['csrf'],'phase':session['phase']}
        if session['phase']=='codes_ack':value['codes']=session['codes']
        handler.reply(value,extra={'Set-Cookie':f'ai_session={token}; HttpOnly; SameSite=Strict; Path=/'},private_view=True)
    def authenticated(self,handler,write=False):
        cookies={p.strip().split('=',1)[0]:p.strip().split('=',1)[1] for p in handler.headers.get('Cookie','').split(';') if '=' in p}
        token=cookies.get('ai_session','');stamp=self.clock()
        with self.server.auth_lock:
            session=self.server.sessions.get(token)
            if not session or session['expires']<=stamp or session['absolute_expires']<=stamp:
                self.server.sessions.pop(token,None);raise PermissionError('请重新登录')
            if write and not secrets.compare_digest(handler.headers.get('X-CSRF',''),session['csrf']):raise PermissionError('请求校验失效，请刷新页面')
        user=self.core.current_user(session['user_id']);record=self.core.mfa.check_epoch(user,session['auth_epoch'])
        path=urlparse(handler.path).path
        if session['phase']=='full':
            if record['state']!='active':raise PermissionError('请完成双重验证后重新登录')
            with self.server.auth_lock:
                if self.server.sessions.get(token) is not session:raise PermissionError('登录会话已改变，请重新登录')
                session['expires']=min(stamp+IDLE_SECONDS,session['absolute_expires'])
        elif path not in PARTIAL_PATHS:raise PermissionError('请先完成双重验证，当前会话没有业务访问权限')
        return user,session,token
    def sensitive(self,path,data):
        return path in SENSITIVE or path in ('/api/records/account','/api/records/capability','/api/records/rule') or path=='/api/action' and data.get('name') in ('delete','revoke','publish','archive','toggle_rule','approve_draft','send')
    def step_up(self,user,session,path,data):
        self.core.mfa.check_epoch(user,session['auth_epoch'])
        if path=='/api/conversations/assign':self.core.assignments.operator(user)
        if path=='/api/leads/bulk':self.core.leadops.operator(user)
        if path in ('/api/scoring-policy','/api/scoring-policy/publish','/api/scoring-policy/restore','/api/scoring-policy/regrade'):self.core.owner(user)
        if path=='/api/oauth/webhook-config':self.core.owner(user)
        if path in ('/api/backup-plan','/api/backup-plan/check'):self.core.owner(user)
        if path in ('/api/settings','/api/users','/api/user-access','/api/system-tasks','/api/backup','/api/backups/restore','/api/backups/restore-stream','/api/export','/api/export/stream','/api/cleanup-account','/api/retention','/api/oauth/start','/api/oauth/finish','/api/oauth/refresh','/api/mfa/member-reset','/api/autocare/mode','/api/autocare/enable-conversation'):
            self.core.owner(user)
        force=path in ('/api/mfa/recovery-codes','/api/mfa/replace','/api/mfa/member-reset')
        field=PASSWORD_FIELDS.get(path,'reauth_password');password=data.get(field,'')
        recent=0<=self.clock()-session.get('mfa_verified_at',0)<RECENT_SECONDS
        if field=='reauth_password' and not password:raise MFARequired('此操作需要再次验证登录密码',need_password=True,need_code=force or not recent)
        self.core.access.reauthenticate(user,password)
        if force or not recent:
            code=data.get('mfa_code','')
            if not code:raise MFARequired('请输入当前验证器的新验证码',need_password=False,need_code=True)
            self.core.mfa.verify(user,session['auth_epoch'],code=code,allow_recovery=False)
            session['mfa_verified_at']=self.clock()
        self.core.mfa.check_epoch(user,session['auth_epoch'])
    def handle(self,handler,path,write,data,user,session,token):
        if not path.startswith('/api/mfa/'):return False
        mfa=self.core.mfa
        with self.server.auth_lock:
            if self.server.sessions.get(token) is not session:raise PermissionError('验证会话已改变，请重新登录')
            if path=='/api/mfa/status' and not write:
                value=mfa.status(user)|{'user':user,'phase':session['phase'],'csrf':session['csrf'],
                    'expires_in':max(0,int(min(session['expires'],session['absolute_expires'])-self.clock()))}
                if session['phase']!='full':value['user']={key:user[key] for key in ('id','name','role')}
                if session['phase']=='codes_ack':value['codes']=session['codes']
                handler.reply(value,private_view=True);return True
            if path=='/api/mfa/verify' and write:
                if session['phase']!='verify':raise PermissionError('当前会话不能提交登录验证码')
                result=mfa.verify(user,session['auth_epoch'],data.get('code',''),data.get('recovery_code',''))
                token,session=self.issue(user,'recover_enroll' if result['recovery'] else 'full',result['epoch'],token)
                if not result['recovery']:self.core.store.log(user,'login',user['id'],'password and TOTP')
            elif path=='/api/mfa/enroll/start' and write:
                handler.reply(mfa.start_enrollment(user,session),private_view=True);return True
            elif path=='/api/mfa/enroll/confirm' and write:
                result=mfa.finish_enrollment(user,session,data.get('code',''))
                token,session=self.issue(user,'codes_ack',result['epoch'],token,result['codes'])
            elif path=='/api/mfa/ack' and write:
                if session['phase']!='codes_ack' or data.get('saved') is not True:raise PermissionError('请先确认已安全保存恢复码')
                token,session=self.issue(user,'full',session['auth_epoch'],token,verified_at=session['mfa_verified_at'])
                self.core.store.log(user,'login',user['id'],'password and enrolled TOTP')
            elif path=='/api/mfa/recovery-codes' and write:
                result=mfa.regenerate_codes(user,session['auth_epoch']);token,session=self.issue(user,'codes_ack',result['epoch'],token,result['codes'])
            elif path=='/api/mfa/replace' and write:
                token,session=self.issue(user,'replace_enroll',session['auth_epoch'],token)
            elif path=='/api/mfa/member-reset' and write:
                result=mfa.reset_member(user,data)
                for key in list(self.server.sessions):
                    if self.server.sessions[key]['user_id']==data.get('id'):self.server.sessions.pop(key)
                handler.reply(result);return True
            else:raise ValueError('双重验证入口或方法不存在')
        self.response(handler,user,token,session);return True
