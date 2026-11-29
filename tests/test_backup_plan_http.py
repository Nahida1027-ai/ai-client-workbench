import unittest
from tests import test_recovery_stream as fixture


class BackupPlanHTTPTests(unittest.TestCase):
    setUp=fixture.RecoveryHTTPTests.setUp
    tearDown=fixture.RecoveryHTTPTests.tearDown
    call=fixture.RecoveryHTTPTests.call
    login=fixture.RecoveryHTTPTests.login
    password=fixture.RecoveryHTTPTests.password
    def data(self):
        return dict(revision=self.svc.backup_plan.state()[0]['revision'],enabled=True,mode='runtime',at='03:00',retention_days=30,password=self.password)
    def test_owner_mfa_password_csrf_and_version_controls(self):
        self.assertEqual(self.call('/api/backup-plan')[0],200)
        data=self.data();self.assertEqual(self.call('/api/backup-plan',dict(data,password='wrong'))[0],403)
        old=self.sessions['owner']['csrf'];self.sessions['owner']['csrf']='wrong'
        try:self.assertEqual(self.call('/api/backup-plan',data)[0],403)
        finally:self.sessions['owner']['csrf']=old
        clock=self.server.auth.clock;self.server.auth.clock=lambda:clock()+600
        try:self.assertEqual(self.call('/api/backup-plan',data)[0],428)
        finally:self.server.auth.clock=clock
        self.assertEqual(self.call('/api/backup-plan',data)[0],200)
        self.assertEqual(self.call('/api/backup-plan',data)[0],400)
        self.assertEqual(self.call('/api/backup',{'password':self.password})[0],200)
        status,body=self.call('/api/backup-plan');self.assertEqual(status,200);self.assertEqual(body['runs'][0]['status'],'SUCCEEDED')
    def test_member_cannot_read_plan_or_change_or_check_task(self):
        self.svc.create_user({'name':'care','password':self.password,'role':'客服','accounts':[self.account['id']]},self.owner);self.login('care',self.password)
        self.assertEqual(self.call('/api/backup-plan',as_user='care')[0],403)
        self.assertEqual(self.call('/api/backup-plan',self.data(),as_user='care')[0],403)
        self.assertEqual(self.call('/api/backup-plan/check',{'password':self.password},as_user='care')[0],403)
