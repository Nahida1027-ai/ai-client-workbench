import concurrent.futures
import json
import tempfile
import unittest
from unittest.mock import patch
import pyotp
from app.store import Store
from app.service import Service
from app.security import unprotect,password_verify


class MFALifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store);self.mfa=self.svc.mfa
        self.user=self.svc.create_user({'name':'mfa-owner','password':'mfa-owner-password'})
        self.timestamp=1800000000;self.mfa.clock=lambda:self.timestamp
    def tearDown(self):self.tmp.cleanup()
    def pending(self,user=None,phase='enroll'):
        user=user or self.user
        return {'phase':phase,'auth_epoch':self.mfa.credential(user['id'])['epoch']}
    def enroll(self,user=None,session=None):
        user=user or self.user;session=session or self.pending(user)
        info=self.mfa.start_enrollment(user,session);code=pyotp.TOTP(info['secret']).at(self.timestamp)
        result=self.mfa.finish_enrollment(user,session,code)
        return info,result
    def code(self,secret):self.timestamp+=30;return pyotp.TOTP(secret).at(self.timestamp)
    def test_enrollment_is_confirmed_and_secret_protected_and_codes_only_hashes(self):
        session=self.pending();info=self.mfa.start_enrollment(self.user,session)
        self.assertEqual(self.mfa.credential(self.user['id'])['state'],'unenrolled')
        self.assertEqual(self.mfa.start_enrollment(self.user,session)['secret'],info['secret']);self.assertTrue(info['qr'].startswith('data:image/svg+xml;base64,'))
        parsed=pyotp.parse_uri(info['uri']);self.assertEqual(parsed.secret,info['secret']);self.assertEqual(parsed.interval,30);self.assertEqual(parsed.digits,6);self.assertEqual(parsed.issuer,'AIClientWorkbench')
        self.assertNotIn(info['secret'],self.store.path.read_bytes().decode('latin1'))
        result=self.mfa.finish_enrollment(self.user,session,pyotp.TOTP(info['secret']).at(self.timestamp));record=self.mfa.credential(self.user['id'])
        self.assertEqual(unprotect(record['secret']),info['secret']);self.assertNotEqual(record['secret'],info['secret']);self.assertNotIn('enroll_secret',session)
        self.assertEqual(len(result['codes']),10);self.assertEqual(len(set(result['codes'])),10)
        with self.store.connect() as db:
            hashes=[r[0] for r in db.execute('SELECT digest FROM mfa_recovery')];logs=json.dumps([dict(r) for r in db.execute('SELECT * FROM audit')])
        self.assertTrue(all(len(value)==64 for value in hashes));self.assertNotIn(info['secret'],logs)
        for code in result['codes']:self.assertNotIn(code,logs);self.assertNotIn(code.replace('-',''),hashes)
    def test_published_rfc_6238_sha1_vectors_and_drift_window(self):
        secret='GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
        for timestamp,expected in [(59,'287082'),(1111111109,'081804'),(1111111111,'050471'),(1234567890,'005924'),(2000000000,'279037'),(20000000000,'353130')]:
            self.timestamp=timestamp;self.assertEqual(pyotp.TOTP(secret).at(timestamp),expected);self.assertEqual(self.mfa._step(secret,expected),timestamp//30)
        self.timestamp=1800000000
        self.assertIsNotNone(self.mfa._step(secret,pyotp.TOTP(secret).at(self.timestamp-30)))
        self.assertIsNotNone(self.mfa._step(secret,pyotp.TOTP(secret).at(self.timestamp+30)))
        self.assertIsNone(self.mfa._step(secret,pyotp.TOTP(secret).at(self.timestamp+90)))
    def test_code_single_use_concurrent_verification_and_clock_rollback(self):
        info,result=self.enroll();code=self.code(info['secret']);epoch=result['epoch']
        def verify():
            try:self.mfa.verify(self.user,epoch,code=code);return True
            except PermissionError:return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:self.assertEqual(sum(pool.map(lambda _:verify(),range(2))),1)
        self.timestamp-=60
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,epoch,code=pyotp.TOTP(info['secret']).at(self.timestamp))
    def test_rate_limit_survives_restart_and_invalid_input_is_counted(self):
        _,result=self.enroll()
        for code in ('not-code','１２３４５６',123456,None,'9999999'):
            with self.assertRaises(PermissionError):self.mfa.verify(self.user,result['epoch'],code=code)
        restarted=Service(self.store).mfa;restarted.clock=lambda:self.timestamp
        with self.assertRaisesRegex(ValueError,'5分钟'):restarted.verify(self.user,result['epoch'],code='000000')
        self.timestamp+=301
        with self.assertRaises(PermissionError):restarted.verify(self.user,result['epoch'],code='invalid')
    def test_recovery_code_is_single_use_and_requires_rebinding_after_restart(self):
        info,result=self.enroll();recovered=self.mfa.verify(self.user,result['epoch'],recovery_code=result['codes'][0])
        self.assertTrue(recovered['recovery']);self.assertNotEqual(recovered['epoch'],result['epoch'])
        with self.assertRaises(PermissionError):self.mfa.check_epoch(self.user,result['epoch'])
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,recovered['epoch'],code=self.code(info['secret']))
        restarted=Service(self.store).mfa;restarted.clock=lambda:self.timestamp
        with self.assertRaises(PermissionError):restarted.verify(self.user,recovered['epoch'],recovery_code=result['codes'][0])
        self.assertEqual(restarted.status(self.user)['recovery_codes_remaining'],9)
        session={'phase':'recover_enroll','auth_epoch':recovered['epoch']};new_info,new_result=self.enroll(session=session)
        self.assertNotEqual(new_info['secret'],info['secret'])
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,new_result['epoch'],recovery_code=result['codes'][1])
    def test_pending_binding_expires_and_wrong_session_epoch_cannot_replace(self):
        session=self.pending();info=self.mfa.start_enrollment(self.user,session);self.timestamp+=301
        with self.assertRaises(PermissionError):self.mfa.finish_enrollment(self.user,session,pyotp.TOTP(info['secret']).at(self.timestamp))
        info,result=self.enroll();replacement={'phase':'replace_enroll','auth_epoch':result['epoch']};self.mfa.start_enrollment(self.user,replacement)
        self.mfa.regenerate_codes(self.user,result['epoch'])
        with self.assertRaises(PermissionError):self.mfa.finish_enrollment(self.user,replacement,pyotp.TOTP(replacement['enroll_secret']).at(self.timestamp))
    def test_regenerated_codes_invalidate_previous_codes_and_sessions(self):
        _,result=self.enroll();new=self.mfa.regenerate_codes(self.user,result['epoch'])
        self.assertNotEqual(new['epoch'],result['epoch'])
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,new['epoch'],recovery_code=result['codes'][0])
        self.assertTrue(self.mfa.verify(self.user,new['epoch'],recovery_code=new['codes'][0])['recovery'])
    def test_restore_keeps_current_factor_used_steps_codes_and_throttle(self):
        info,result=self.enroll();backup=self.store.backup()
        recovered=self.mfa.verify(self.user,result['epoch'],recovery_code=result['codes'][0]);new_info,new_result=self.enroll(session={'phase':'recover_enroll','auth_epoch':recovered['epoch']})
        used=self.code(new_info['secret']);self.mfa.verify(self.user,new_result['epoch'],code=used)
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,new_result['epoch'],code='invalid')
        self.svc.backups.restore(self.user,backup,'mfa-owner-password');record=self.mfa.credential(self.user['id'])
        self.assertEqual(unprotect(record['secret']),new_info['secret']);self.assertNotEqual(record['epoch'],new_result['epoch'])
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,record['epoch'],code=used)
        with self.assertRaises(PermissionError):self.mfa.verify(self.user,record['epoch'],recovery_code=result['codes'][0])
        with self.store.connect() as db:self.assertGreaterEqual(db.execute('SELECT failures FROM mfa_limits WHERE user_id=?',(self.user['id'],)).fetchone()[0],2)
    def test_owner_reset_changes_both_member_credentials_and_cannot_reset_owner(self):
        staff=self.svc.create_user({'name':'staff','password':'staff-old-password','role':'客服'},self.user)
        _,old=self.enroll(staff)
        self.mfa.reset_member(self.user,{'id':staff['id'],'new_password':'staff-new-password','reason':'已当面核对成员身份，重置两个登录凭据'})
        record=self.mfa.credential(staff['id']);self.assertEqual(record['state'],'unenrolled');self.assertNotEqual(record['epoch'],old['epoch'])
        with self.assertRaises(PermissionError):self.svc.authenticate('staff','staff-old-password')
        self.assertEqual(self.svc.authenticate('staff','staff-new-password')['id'],staff['id'])
        for owner in (self.user,staff):
            with self.assertRaises(PermissionError):self.mfa.reset_member(owner,{'id':self.user['id'],'new_password':'another-password','reason':'尝试不允许的所有者重置操作'})
    def test_running_instance_prevents_database_migration_before_lock(self):
        import app.main as launcher
        with patch('sys.argv',['launcher.py','--headless','--data-dir',self.tmp.name]),patch('msvcrt.locking',side_effect=OSError('fixture running instance')),patch.object(launcher,'Store') as storage:
            launcher.main();storage.assert_not_called()
