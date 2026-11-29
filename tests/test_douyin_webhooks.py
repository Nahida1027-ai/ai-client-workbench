import hashlib
import http.client
import json
import threading
import unittest
from contextlib import closing
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse

from app.douyin_webhooks import CALLBACK_PATH, DouyinWebhookServer
from app.security import protect
from app.store import now
from tests import test_mfa_http, test_workflows


class WebhookTests(unittest.TestCase):
    application_id = 'fixture-website-app'
    secret = 'fixture-webhook-secret'
    identity = 'fixture-business-openid'

    def setUp(self):
        test_workflows.WorkflowTests.setUp(self)
        self.addCleanup(self.tmp.cleanup)
        self.svc.douyin_webhooks.configure(self.owner, {'application_id': self.application_id, 'action': 'set', 'client_secret': self.secret})
        self.listener = DouyinWebhookServer(self.svc, 0)
        self.thread = threading.Thread(target=self.listener.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_listener)

    def close_listener(self):
        self.listener.shutdown()
        self.listener.server_close()
        self.thread.join(timeout=3)

    def grant(self, account=None):
        account = account or self.a
        begin = self.svc.oauth_start(self.owner, account['id'], {'client_key': self.application_id,
            'client_secret': self.secret, 'redirect_uri': 'https://example.invalid/cb', 'scope': 'user_info,video.list'})
        state = parse_qs(urlparse(begin['url']).query)['state'][0]
        return {'callback_url': 'https://example.invalid/cb?' + urlencode({'state': state, 'code': 'fixture-code'})}

    def token_response(self):
        return {'data': {'error_code': 0, 'open_id': self.identity, 'access_token': 'fixture-access-token',
                         'refresh_token': 'fixture-refresh-token', 'expires_in': 86400, 'refresh_expires_in': 172800,
                         'scope': 'user_info,video.list'}}

    def authorize(self):
        callback = self.grant()
        with patch('app.service.remote_json', return_value=self.token_response()):
            return self.svc.oauth_finish(self.owner, self.a['id'], callback)

    def event(self, scopes=None, identity=None, kind='unauthorize'):
        value = {'event': kind, 'client_key': self.application_id, 'from_user_id': identity or self.identity,
                 'content': {'scopes': [] if scopes is None else scopes}}
        return json.dumps(value, ensure_ascii=False).encode('utf-8')

    def sign(self, body):
        return hashlib.sha1(self.secret.encode('utf-8') + body).hexdigest()

    def post(self, body, message_id='msg-1', signature=None, path=CALLBACK_PATH, include_signature=True):
        headers = {'Content-Type': 'application/json'}
        if include_signature:
            headers['X-Douyin-Signature'] = self.sign(body) if signature is None else signature
        if message_id is not None:
            headers['Msg-Id'] = message_id
        with closing(http.client.HTTPConnection('127.0.0.1', self.listener.server_port, timeout=5)) as connection:
            connection.request('POST', path, body, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())

    def counts(self):
        return self.svc.douyin_webhooks.config(self.owner, self.application_id)['receipts']

    def seed_queue(self):
        with self.store.connect() as db:
            for status in ('QUEUED', 'RESERVED', 'CALLING', 'UNKNOWN', 'ACCEPTED'):
                db.execute('INSERT INTO delivery_jobs VALUES (?,?,?,?,?,?,?,?)',
                           (status, 'fixture-draft', self.a['id'], 'fixture-'+status, status, protect('{}'), now(), now()))
            for status in ('RESERVED', 'UNKNOWN', 'ACCEPTED'):
                db.execute('INSERT INTO quota_usage VALUES (?,?,?,?)', ('fixture', status, 1, status))

    def queue(self):
        with self.store.connect() as db:
            return dict(db.execute('SELECT id,status FROM delivery_jobs'))

    def test_handshake_signature_raw_body_and_independent_listener(self):
        before = self.authorize()
        challenge = json.dumps({'event': 'verify_webhook', 'client_key': self.application_id,
                                'content': {'challenge': 12345}}).encode()
        self.assertEqual(self.post(challenge), (200, {'challenge': 12345}))
        self.assertEqual(self.post(challenge, include_signature=False), (200, {'challenge': 12345}))
        raw = self.event()
        self.assertEqual(self.post(raw + b' ', signature=self.sign(raw))[0], 403)
        self.assertEqual(self.post(raw, include_signature=False)[0], 403)
        self.assertEqual(self.post(raw, path='/api/oauth/webhook-config')[0], 404)
        self.assertEqual(self.post(raw[:-1] + b',"event":"unauthorize"}')[0], 400)
        self.assertEqual(self.store.get(self.a['id']), before)
        self.assertEqual(self.counts(), {})

    def test_atomic_revocation_cancels_unsent_and_replay_does_not_cancel_new_grant(self):
        account = self.authorize()
        self.seed_queue()
        raw = self.event(scopes=['video.list'])
        self.assertEqual(self.post(raw), (200, {'status': 'received'}))
        revoked = self.store.get(self.a['id'])
        self.assertEqual((revoked['status'], revoked['scope'], revoked['expires_at']), ('平台已撤权', '', ''))
        self.assertEqual(revoked['grant_version'], account['grant_version'] + 1)
        self.assertEqual(self.store.secret('token:' + self.a['id']), '')
        self.assertEqual(self.queue(), {'QUEUED': 'CANCELLED', 'RESERVED': 'CANCELLED', 'CALLING': 'CALLING',
                                       'UNKNOWN': 'UNKNOWN', 'ACCEPTED': 'ACCEPTED'})
        with self.store.connect() as db:
            quotas = dict(db.execute('SELECT job_id,status FROM quota_usage'))
            self.assertEqual(quotas, {'RESERVED': 'RELEASED', 'UNKNOWN': 'UNKNOWN', 'ACCEPTED': 'ACCEPTED'})
        reauthorized = self.authorize()
        self.assertEqual(self.post(raw), (200, {'status': 'duplicate'}))
        self.assertEqual(self.store.get(self.a['id']), reauthorized)
        self.assertEqual(self.post(raw, message_id='new-provider-event')[0], 200)
        self.assertEqual(self.counts(), {'revoked': 2})

    def test_unmatched_account_is_quarantined_and_unrelated_scope_preserves_grant(self):
        before = self.authorize()
        other = self.store.put('account', dict(self.b, platform='抖音', external_id=self.identity,
                                               application_id='other-app', status='已授权'), '', self.b['id'], self.b['version'])
        self.assertEqual(self.post(self.event(scopes=['im.direct_message']))[0], 200)
        self.assertEqual(self.post(self.event(identity='unmapped-identity'), message_id='msg-2')[0], 200)
        self.assertEqual(self.post(self.event(identity='different-identity'), message_id='msg-2')[0], 400)
        self.assertEqual(self.store.get(self.a['id']), before)
        self.assertEqual(self.store.get(other['id']), other)
        self.assertEqual(self.counts(), {'unrelated_scope': 1, 'unmapped': 1})
        with self.store.connect() as db:
            row = db.execute("SELECT account_id,payload FROM douyin_inbox WHERE status='unmapped'").fetchone()
            self.assertEqual(row['account_id'], '')
            self.assertTrue(row['payload'])
            self.assertNotIn('unmapped-identity', row['payload'])

    def test_failed_transaction_can_retry_and_maintenance_returns_retryable_status(self):
        account = self.authorize()
        self.seed_queue()
        raw = self.event()
        with self.svc.gate.exclusive():
            self.assertEqual(self.post(raw)[0], 503)
        with patch.object(self.store, 'log', side_effect=RuntimeError('synthetic audit failure')):
            status, response = self.post(raw)
        self.assertEqual(status, 503)
        self.assertNotIn('synthetic', json.dumps(response))
        self.assertEqual(self.store.get(self.a['id']), account)
        self.assertTrue(self.store.secret('token:' + self.a['id']))
        self.assertEqual(self.queue()['RESERVED'], 'RESERVED')
        self.assertEqual(self.counts(), {})
        self.assertEqual(self.post(raw)[0], 200)
        self.assertEqual(self.queue()['RESERVED'], 'CANCELLED')

    def test_revocation_during_first_code_exchange_does_not_revive_grant(self):
        callback = self.grant()

        def late_response(*args, **kwargs):
            self.assertEqual(self.post(self.event())[0], 200)
            return self.token_response()

        with patch('app.service.remote_json', side_effect=late_response):
            with self.assertRaisesRegex(ValueError, '授权期间收到平台撤权通知'):
                self.svc.oauth_finish(self.owner, self.a['id'], callback)
        self.assertEqual(self.store.secret('token:' + self.a['id']), '')
        self.assertEqual(self.counts(), {'unmapped': 1})

    def test_restore_preserves_current_receipts_and_clears_webhook_secret(self):
        self.authorize()
        backup = self.store.backup()
        raw = self.event()
        self.assertEqual(self.post(raw)[0], 200)
        self.svc.backups.restore(self.owner, backup, 'test-password-123')
        self.assertEqual(self.counts(), {'revoked': 1})
        self.assertEqual(self.post(raw)[0], 403)
        self.svc.douyin_webhooks.configure(self.owner, {'application_id': self.application_id, 'action': 'set', 'client_secret': self.secret})
        reauthorized = self.authorize()
        self.assertEqual(self.post(raw), (200, {'status': 'duplicate'}))
        self.assertEqual(self.store.get(self.a['id']), reauthorized)

    def test_refresh_scope_reduction_invalidates_unsent_work_and_clears_empty_grant(self):
        before = self.authorize()
        self.seed_queue()
        response = self.token_response()
        response['data']['scope'] = 'user_info'
        with patch('app.douyin_oauth.remote_json', return_value=response):
            current = self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        self.assertEqual(current['grant_version'], before['grant_version'] + 1)
        self.assertEqual(self.queue()['RESERVED'], 'CANCELLED')
        self.assertEqual(self.queue()['CALLING'], 'CALLING')
        response['data']['scope'] = 'im.direct_message'
        with patch('app.douyin_oauth.remote_json', return_value=response):
            current = self.svc.douyin_oauth.refresh(self.owner, self.a['id'])
        self.assertEqual((current['status'], current['scope'], current['expires_at']), ('需要重新授权', '', ''))
        self.assertEqual(self.store.secret('token:' + self.a['id']), '')


class WebhookConfigHTTPTests(unittest.TestCase):
    setUp = test_mfa_http.MFAGatewayTests.setUp
    tearDown = test_mfa_http.MFAGatewayTests.tearDown
    call = test_mfa_http.MFAGatewayTests.call
    setup = test_mfa_http.MFAGatewayTests.setup
    enroll = test_mfa_http.MFAGatewayTests.enroll
    full = test_mfa_http.MFAGatewayTests.full

    def test_configuration_reauthenticates_owner_and_never_returns_secret(self):
        self.full()
        payload = {'application_id': 'fixture-app', 'action': 'set', 'client_secret': 'fixture-secret'}
        self.assertEqual(self.call('/api/oauth/webhook-config', payload, session={})[0], 403)
        self.assertEqual(self.call('/api/oauth/webhook-config', payload)[0], 428)
        payload['reauth_password'] = 'mfa-http-owner-password'
        status, result = self.call('/api/oauth/webhook-config', payload)
        self.assertEqual(status, 200, result)
        self.assertTrue(result['configured'])
        self.assertIsNone(result['listener_port'])
        self.assertNotIn('fixture-secret', json.dumps(result))
        status, result = self.call('/api/oauth/webhook-config?application_id=fixture-app')
        self.assertEqual(status, 200, result)
        self.assertTrue(result['configured'])
        status, result = self.call('/api/oauth/webhook-config', dict(payload, action='remove'))
        self.assertEqual(status, 200, result)
        self.assertFalse(result['configured'])


if __name__ == '__main__':
    unittest.main()
