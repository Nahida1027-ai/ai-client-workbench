"""TOTP lifecycle, atomic replay prevention, recovery and persistent throttling.

The HTTP gateway owns sessions. Pending secrets and plaintext recovery codes never
enter business records, generic settings, logs or a remote QR-code service.
"""
import base64
import hashlib
import hmac
import io
import re
import secrets
import time
import pyotp
import qrcode
import qrcode.image.svg
from .security import protect,unprotect,password_hash,password_verify
from .store import uid
from .privacy import mask_text

PARTIAL_SECONDS=300
RECENT_SECONDS=300
IDLE_SECONDS=1800
ABSOLUTE_SECONDS=8*3600


class MFARequired(PermissionError):
    def __init__(self,message='请再次验证身份',need_password=False,need_code=True):
        super().__init__(message);self.need_password=need_password;self.need_code=need_code


class MFA:
    def __init__(self,core):self.core=core;self.store=core.store;self.clock=time.time
    def member(self,user):
        if self.core.systems.is_actor(user):raise PermissionError('系统任务不能注册或使用成员验证因素')
        return self.core.current_user(user['id'])
    def credential(self,user_id,db=None):
        if db is None:
            with self.store.lock,self.store.connect() as connection:return self.credential(user_id,connection)
        row=db.execute('SELECT * FROM mfa_credentials WHERE user_id=?',(user_id,)).fetchone()
        if not row:
            db.execute('INSERT INTO mfa_credentials VALUES (?,?,?,?,?)',(user_id,uid(),'','unenrolled',-1))
            row=db.execute('SELECT * FROM mfa_credentials WHERE user_id=?',(user_id,)).fetchone()
        return dict(row)
    def check_epoch(self,user,epoch,db=None):
        user=self.member(user);record=self.credential(user['id'],db)
        if not isinstance(epoch,str) or not hmac.compare_digest(record['epoch'],epoch):raise PermissionError('验证设置已改变，请重新登录')
        return record
    @staticmethod
    def recovery_digest(user_id,code):
        return hashlib.sha256((user_id+'\0'+code).encode()).hexdigest()
    def _codes(self,user_id,db):
        values=set()
        while len(values)<10:values.add(secrets.token_hex(16).upper())
        db.execute('DELETE FROM mfa_recovery WHERE user_id=?',(user_id,))
        db.executemany('INSERT INTO mfa_recovery VALUES (?,?,0)',[(user_id,self.recovery_digest(user_id,code)) for code in values])
        return ['-'.join(code[i:i+8] for i in range(0,32,8)) for code in sorted(values)]
    def _limited(self,user_id,db):
        current=self.clock();row=db.execute('SELECT * FROM mfa_limits WHERE user_id=?',(user_id,)).fetchone()
        if row and row['locked_until']>current:raise ValueError('验证失败过多，请5分钟后重试')
        return row
    def _failed(self,user_id,db):
        current=self.clock();row=db.execute('SELECT * FROM mfa_limits WHERE user_id=?',(user_id,)).fetchone()
        failures=row['failures']+1 if row and current-row['window_start']<300 else 1
        start=row['window_start'] if row and current-row['window_start']<300 else current
        db.execute('INSERT OR REPLACE INTO mfa_limits VALUES (?,?,?,?)',(user_id,failures,start,current+300 if failures>=5 else 0))
    def _passed(self,user_id,db):db.execute('DELETE FROM mfa_limits WHERE user_id=?',(user_id,))
    def _step(self,secret,code,last_step=-1):
        if not isinstance(code,str) or not re.fullmatch(r'[0-9]{6}',code):return None
        counter=int(self.clock()//30);totp=pyotp.TOTP(secret)
        accepted=None
        for step in (counter,counter-1,counter+1):
            if step>=0 and hmac.compare_digest(totp.at(step*30),code) and step>last_step:accepted=max(step,accepted if accepted is not None else step)
        return accepted
    def verify(self,user,epoch,code='',recovery_code='',allow_recovery=True):
        user=self.member(user);result=None
        with self.store.lock,self.store.connect() as db:
            record=self.check_epoch(user,epoch,db);self._limited(user['id'],db)
            if code and not recovery_code and record['state']=='active':
                step=self._step(unprotect(record['secret']),code,record['last_step'])
                if step is not None:
                    db.execute('UPDATE mfa_credentials SET last_step=? WHERE user_id=?',(step,user['id']))
                    result={'recovery':False,'epoch':epoch}
            elif allow_recovery and recovery_code and not code and record['state'] in ('active','recovery_required'):
                value=recovery_code.replace('-','').replace(' ','').upper() if isinstance(recovery_code,str) and len(recovery_code)<=128 else ''
                if re.fullmatch(r'[A-F0-9]{32}',value):
                    digest=self.recovery_digest(user['id'],value)
                    changed=db.execute('UPDATE mfa_recovery SET used=1 WHERE user_id=? AND digest=? AND used=0',(user['id'],digest)).rowcount
                    if changed:
                        epoch=uid();db.execute("UPDATE mfa_credentials SET epoch=?,state='recovery_required' WHERE user_id=?",(epoch,user['id']))
                        result={'recovery':True,'epoch':epoch}
            if result:
                self._passed(user['id'],db);self.store.log(user,'security.mfa_recovered' if result['recovery'] else 'security.mfa_verified',user['id'],db=db)
            else:
                self._failed(user['id'],db);self.store.log(user,'security.mfa_failed',user['id'],db=db)
        if result is None:raise PermissionError('验证码错误、过期或已使用；请等待下一组验证码，或使用未用过的恢复码')
        return result
    def start_enrollment(self,user,session):
        user=self.member(user);record=self.check_epoch(user,session.get('auth_epoch'))
        expected={'enroll':'unenrolled','recover_enroll':'recovery_required','replace_enroll':'active'}
        if session.get('phase') not in expected or record['state']!=expected[session['phase']]:raise PermissionError('当前会话不能绑定验证器')
        if session.get('enroll_secret') and self.clock()-session.get('enroll_created',0)<PARTIAL_SECONDS:secret=session['enroll_secret']
        else:
            secret=pyotp.random_base32();session.update(enroll_secret=secret,enroll_created=self.clock())
        uri=pyotp.TOTP(secret).provisioning_uri(name=user['name'],issuer_name='AIClientWorkbench')
        image=qrcode.make(uri,image_factory=qrcode.image.svg.SvgPathImage,box_size=5,border=4)
        buffer=io.BytesIO();image.save(buffer)
        return {'secret':secret,'uri':uri,'qr':'data:image/svg+xml;base64,'+base64.b64encode(buffer.getvalue()).decode(),
                'expires_in':max(0,int(PARTIAL_SECONDS-(self.clock()-session['enroll_created'])))}
    def finish_enrollment(self,user,session,code):
        user=self.member(user);phase=session.get('phase');secret=session.get('enroll_secret');created=session.get('enroll_created',0)
        if phase not in ('enroll','recover_enroll','replace_enroll') or not secret or self.clock()-created>=PARTIAL_SECONDS:raise PermissionError('绑定请求不存在或已过期，请重新登录后绑定')
        result=None
        with self.store.lock,self.store.connect() as db:
            record=self.check_epoch(user,session.get('auth_epoch'),db);self._limited(user['id'],db)
            expected={'enroll':'unenrolled','recover_enroll':'recovery_required','replace_enroll':'active'}
            if record['state']!=expected[phase]:raise PermissionError('验证状态已改变，请重新登录')
            step=self._step(secret,code)
            if step is None:self._failed(user['id'],db);self.store.log(user,'security.mfa_enrollment_failed',user['id'],db=db)
            else:
                epoch=uid();db.execute("UPDATE mfa_credentials SET epoch=?,secret=?,state='active',last_step=? WHERE user_id=?",(epoch,protect(secret),step,user['id']))
                codes=self._codes(user['id'],db);self._passed(user['id'],db)
                self.store.log(user,'security.mfa_enrolled',user['id'],phase,db=db)
                result={'epoch':epoch,'codes':codes}
        if result is None:raise PermissionError('验证码错误或过期，请核对验证器并重试')
        session.pop('enroll_secret',None);session.pop('enroll_created',None)
        return result
    def regenerate_codes(self,user,epoch):
        user=self.member(user)
        with self.store.lock,self.store.connect() as db:
            record=self.check_epoch(user,epoch,db)
            if record['state']!='active':raise PermissionError('请先完成验证器绑定')
            epoch=uid();codes=self._codes(user['id'],db)
            db.execute('UPDATE mfa_credentials SET epoch=? WHERE user_id=?',(epoch,user['id']))
            self.store.log(user,'security.mfa_codes_regenerated',user['id'],db=db)
        return {'epoch':epoch,'codes':codes}
    def reset_member(self,owner,data):
        owner=self.member(owner);self.core.owner(owner)
        reason=mask_text(str(data.get('reason','')).strip())
        if not 8<=len(reason)<=300:raise ValueError('请填写8至300字的成员重置核对依据')
        encoded=password_hash(data.get('new_password',''))
        with self.store.lock,self.store.connect() as db:
            target=db.execute('SELECT * FROM users WHERE id=?',(data.get('id'),)).fetchone()
            if not target or target['role']=='所有者' or target['id']==owner['id']:raise PermissionError('不能通过此入口重置自己或所有者的双重验证')
            db.execute('UPDATE users SET password=? WHERE id=?',(encoded,target['id']))
            db.execute('INSERT OR REPLACE INTO mfa_credentials VALUES (?,?,?,?,?)',(target['id'],uid(),'','unenrolled',-1))
            db.execute('DELETE FROM mfa_recovery WHERE user_id=?',(target['id'],));db.execute('DELETE FROM mfa_limits WHERE user_id=?',(target['id'],))
            self.store.log(owner,'security.member_credentials_reset',target['id'],reason,db=db)
        return {'reset':True,'message':'登录密码和双重验证已一起重置；请通过你确认的安全方式告知成员新密码，成员下次登录须重新绑定验证器'}
    def status(self,user):
        user=self.member(user);record=self.credential(user['id'])
        with self.store.connect() as db:remaining=db.execute('SELECT count(*) FROM mfa_recovery WHERE user_id=? AND used=0',(user['id'],)).fetchone()[0]
        return {'enrolled':record['state']=='active','recovery_required':record['state']=='recovery_required','recovery_codes_remaining':remaining}
