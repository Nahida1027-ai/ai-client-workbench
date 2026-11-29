import datetime as dt
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse

from app.douyin_oauth import REFRESH_URL, TOKEN_URL
from tests import test_mfa_http, test_workflows


class DouyinOAuthTests(unittest.TestCase):
    setUp = test_workflows.WorkflowTests.setUp
    tearDown = test_workflows.WorkflowTests.tearDown

    def begin(self, **extra):
        data = {'client_key': 'fixture-app', 'client_secret': 'fixture-app-secret', 'scope': 'user_info,video.list',
                'redirect_uri': 'https://example.invalid/callback'}
        data.update(extra)
        opened = self.svc.oauth_start(self.owner, self.a['id'], data)
        state = parse_qs(urlparse(opened['url']).query)['state'][0]
        callback = data['redirect_uri'] + '?' + urlencode({'state': state, 'code': 'synthetic-code'})
        return opened, callback

    def response(self, **extra):
        fields = {'error_code': 0, 'open_id': 'fixture-open-id', 'access_token': 'fixture-access',
                  'refresh_token': 'fixture-refresh', 'expires_in': 86400, 'refresh_expires_in': 180000,
                  'scope': 'user_info,video.list'}
        fields.update(extra)
        return {'data': fields, 'message': 'success'}

    def connect(self):
        _, callback = self.begin()
        with patch('app.service.remote_json', return_value=self.response()):
            return self.svc.oauth_finish(self.owner, self.a['id'], {'callback_url': callback})

    def token(self):
        return json.loads(self.store.secret('token:' + self.a['id']) or '{}')

    def test_exchange_is_single_use_and_saves_only_requested_scopes_and_credentials(self):
        opened, callback = self.begin(reauth_password='fixture-local-password', mfa_code='fixture-factor')
        self.assertNotIn('fixture-app-secret', opened['url'])
        pending = self.store.secret('oauth:' + self.a['id'])
        self.assertNotIn('fixture-local-password', pending)
        self.assertNotIn('fixture-factor', pending)
        with patch('app.service.remote_json', return_value=self.response(scope='user_info,im.direct_message')) as request:
            with self.assertRaisesRegex(ValueError, '唯一'):
                self.svc.oauth_finish(self.owner, self.a['id'], {'callback_url': callback + '&code=duplicate'})
            saved = self.svc.oauth_finish(self.owner, self.a['id'], {'callback_url': callback})
            with self.assertRaisesRegex(ValueError, '过期'):
                self.svc.oauth_finish(self.owner, self.a['id'], {'callback_url': callback})
        request.assert_called_once_with(TOKEN_URL, {'client_key': 'fixture-app', 'client_secret': 'fixture-app-secret',
                                                   'code': 'synthetic-code', 'grant_type': 'authorization_code'}, form=True)
        self.assertEqual(saved['scope'], 'user_info')
        self.assertEqual(self.token()['scope'], 'user_info')
        self.assertNotIn('client_secret', self.token())
        self.assertNotIn('fixture-access', json.dumps(saved))
        with self.store.connect() as db:
            stored = db.execute('SELECT value FROM secrets WHERE key=?', ('token:' + self.a['id'],)).fetchone()[0]
        self.assertNotIn('fixture-access', stored)

    def test_refresh_uses_form_and_never_extends_the_renewal_deadline_or_scopes(self):
        account = self.connect()
        previous = self.token()
        with patch('app.douyin_oauth.remote_json', return_value=self.response(access_token='refreshed', refresh_expires_in='2592000',
                                                                            scope='user_info,video.list,im.direct_message')) as request:
            result = self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        request.assert_called_once_with(REFRESH_URL, {'client_key': 'fixture-app', 'grant_type': 'refresh_token',
                                                     'refresh_token': 'fixture-refresh'}, form=True)
        self.assertEqual(result['scope'], account['scope'])
        self.assertEqual(result['grant_version'], account['grant_version'])
        self.assertEqual(self.token()['refresh_deadline_at'], previous['refresh_deadline_at'])
        self.assertEqual(self.token()['access_token'], 'refreshed')
        with patch('app.douyin_oauth.remote_json', return_value=self.response(scope='user_info')):
            narrowed = self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        self.assertEqual(narrowed['scope'], 'user_info')
        self.assertEqual(narrowed['grant_version'], account['grant_version'] + 1)

    def test_invalid_provider_identity_and_expired_legacy_grant_fail_without_writing(self):
        account = self.connect()
        previous = self.token()
        with patch('app.douyin_oauth.remote_json', return_value=self.response(open_id='different-account')):
            with self.assertRaisesRegex(ValueError, '不匹配'):
                self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        self.assertEqual(self.store.get(account['id']), account)
        self.assertEqual(self.token(), previous)
        with patch('app.douyin_oauth.remote_json', return_value=self.response(error_code=10010, description='sensitive provider body')):
            with self.assertRaisesRegex(ValueError, '重新发起官方授权') as error:
                self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        self.assertNotIn('sensitive provider body', str(error.exception))
        legacy = dict(previous, obtained_at=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=40)).isoformat(),
                      refresh_expires_in=2592000)
        del legacy['refresh_deadline_at']
        self.store.secret('token:' + account['id'], json.dumps(legacy))
        with patch('app.douyin_oauth.remote_json') as request:
            with self.assertRaisesRegex(ValueError, '已过期'):
                self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        request.assert_not_called()

    def test_inflight_refresh_does_not_resurrect_a_disconnected_account(self):
        self.connect()
        started, resume = threading.Event(), threading.Event()

        def response(*args, **kwargs):
            started.set()
            self.assertTrue(resume.wait(10))
            return self.response(access_token='late-token')

        with patch('app.douyin_oauth.remote_json', side_effect=response) as remote, ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.svc.douyin_oauth.refresh, self.owner, self.a['id'])
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(ValueError, '正在刷新'):
                    self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
                self.svc.action(self.owner, 'revoke', self.a['id'])
            finally:
                resume.set()
            with self.assertRaisesRegex(ValueError, '已改变'):
                pending.result(timeout=5)
            self.assertEqual(remote.call_count, 1)
        self.assertEqual(self.store.get(self.a['id'])['status'], '本地已断开')
        self.assertEqual(self.token(), {})

    def test_newer_authorization_request_survives_late_previous_exchange(self):
        _, first = self.begin()

        def response(*args, **kwargs):
            self.begin(client_key='newer-app')
            return self.response()

        with patch('app.service.remote_json', side_effect=response):
            with self.assertRaisesRegex(ValueError, '已改变'):
                self.svc.oauth_finish(self.owner, self.a['id'], {'callback_url': first})
        self.assertEqual(self.token(), {})
        pending = json.loads(self.store.secret('oauth:' + self.a['id']))
        self.assertEqual(pending['client_key'], 'newer-app')

    def test_audit_failure_rolls_back_account_and_credentials(self):
        _, callback = self.begin()
        account = self.store.get(self.a['id'])
        with patch('app.service.remote_json', return_value=self.response()), patch.object(self.store, 'log', side_effect=RuntimeError('audit failure')):
            with self.assertRaisesRegex(RuntimeError, 'audit failure'):
                self.svc.oauth_finish(self.owner, self.a['id'], {'callback_url': callback})
        self.assertEqual(self.store.get(self.a['id']), account)
        self.assertEqual(self.token(), {})
        self.assertEqual(self.store.secret('oauth:' + self.a['id']), '')

    def test_same_app_identity_cannot_bind_two_local_accounts(self):
        first = self.connect()
        second = self.svc.save(self.owner, 'account', {'name': '另一个登记', 'platform': '抖音', 'business_line': '游戏'})
        self.a = second
        _, callback = self.begin()
        with patch('app.service.remote_json', return_value=self.response()):
            with self.assertRaisesRegex(ValueError, '已在此应用下登记'):
                self.svc.oauth_finish(self.owner, second['id'], {'callback_url': callback})
        self.assertEqual(self.store.get(first['id']), first)
        self.assertEqual(self.store.get(second['id']), second)
        self.assertEqual(self.token(), {})


class DouyinOAuthHTTPTests(unittest.TestCase):
    setUp = test_mfa_http.MFAGatewayTests.setUp
    tearDown = test_mfa_http.MFAGatewayTests.tearDown
    call = test_mfa_http.MFAGatewayTests.call
    setup = test_mfa_http.MFAGatewayTests.setup
    enroll = test_mfa_http.MFAGatewayTests.enroll
    full = test_mfa_http.MFAGatewayTests.full
    code = test_mfa_http.MFAGatewayTests.code
    begin = DouyinOAuthTests.begin
    response = DouyinOAuthTests.response
    connect = DouyinOAuthTests.connect

    def test_refresh_requires_complete_owner_session_password_and_current_factor(self):
        self.full()
        self.owner = self.call('/api/me')[1]['user']
        self.a = self.svc.save(self.owner, 'account', {'name': '抖音授权续期验收', 'platform': '抖音', 'business_line': '游戏'})
        self.connect()
        payload = {'account_id': self.a['id'], 'reauth_password': 'mfa-http-owner-password'}
        with patch('app.douyin_oauth.remote_json', return_value=self.response(access_token='fixture-refreshed')) as request:
            self.assertEqual(self.call('/api/oauth/refresh', payload, session={})[0], 403)
            self.assertEqual(self.call('/api/oauth/refresh', dict(payload, reauth_password='wrong-password'))[0], 403)
            self.stamp += 310
            status, challenge = self.call('/api/oauth/refresh', payload)
            self.assertEqual(status, 428)
            self.assertTrue(challenge['need_code'])
            request.assert_not_called()
            status, account = self.call('/api/oauth/refresh', dict(payload, mfa_code=self.code()))
            self.assertEqual(status, 200, account)
            self.assertEqual(account['status'], '已授权')
            self.assertNotIn('fixture-refreshed', json.dumps(account))
            self.assertNotIn('fixture-refresh', json.dumps(account))
        request.assert_called_once()


if __name__ == '__main__':
    unittest.main()
