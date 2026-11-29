"""Verified website-app revocations on a callback-only loopback listener."""

import datetime as dt
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import threading

from .security import protect
from .maintenance import MaintenanceBusy


CALLBACK_PATH = '/webhooks/douyin'
MAX_BODY = 65536
REVOCATION_REASON = '抖音平台已撤销账号授权，请重新授权及审核发送'


def object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('回调包含重复字段')
        result[key] = value
    return result


def parse_body(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BODY:
        raise ValueError('回调正文大小无效')
    result = json.loads(raw.decode('utf-8'), object_pairs_hook=object_without_duplicates)
    if not isinstance(result, dict) or not isinstance(result.get('content'), dict):
        raise ValueError('回调格式无效')
    return result


def identifier(value, label):
    if not isinstance(value, str) or not 1 <= len(value) <= 256 or any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError(label + '无效')
    return value


def verify_signature(raw, secret, signature):
    if not isinstance(signature, str) or not re.fullmatch('[0-9a-fA-F]{40}', signature):
        raise PermissionError('回调签名无效')
    # Platform wire protocol: hash the UTF-8 app secret followed by the exact received bytes.
    expected = hashlib.sha1(secret.encode('utf-8') + raw).hexdigest()
    if not secrets.compare_digest(expected, signature.lower()):
        raise PermissionError('回调签名无效')


def identity_digest(identity):
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()


class DouyinWebhooks:
    def __init__(self, core):
        self.core = core
        self.store = core.store
        self.listener_port = None

    def owner(self, user):
        fresh = self.core.current_user(user['id'])
        self.core.owner(fresh)
        return fresh

    def config(self, user, application_id):
        self.owner(user)
        application_id = identifier(application_id, '应用标识')
        with self.store.connect() as db:
            counts = {row['status']: row['count'] for row in db.execute(
                'SELECT status,count(*) AS count FROM douyin_inbox WHERE application_id=? GROUP BY status', (application_id,))}
            configured = bool(self.store.secret('douyin-webhook:' + application_id, db=db))
        return {'application_id': application_id, 'configured': configured, 'listener_port': self.listener_port,
                'callback_path': CALLBACK_PATH, 'receipts': counts}

    def configure(self, user, data):
        application_id = identifier(data.get('application_id'), '应用标识')
        action = data.get('action')
        if action not in ('set', 'remove'):
            raise ValueError('请选择设置或移除验签密钥')
        secret = identifier(data.get('client_secret'), '验签密钥') if action == 'set' else ''
        with self.store.lock, self.store.connect() as db:
            owner = self.owner(user)
            self.store.secret('douyin-webhook:' + application_id, secret, db=db)
            self.store.log(owner, 'oauth.webhook_configured', detail='配置验签密钥' if secret else '移除验签密钥', db=db)
        return self.config(user, application_id)

    def receive(self, raw, signature, message_id=None):
        event = parse_body(raw)
        application_id = identifier(event.get('client_key'), '应用标识')
        kind = identifier(event.get('event'), '事件名')
        if message_id is not None:
            message_id = identifier(message_id, '消息编号')
        with self.store.lock, self.store.connect() as db:
            secret = self.store.secret('douyin-webhook:' + application_id, db=db)
            if not secret:
                raise PermissionError('回调应用未配置')
            if kind == 'verify_webhook':
                if signature is not None:
                    verify_signature(raw, secret, signature)
                challenge = event['content'].get('challenge')
                if type(challenge) is not int:
                    raise ValueError('验证请求缺少数字 challenge')
                return {'challenge': challenge}
            verify_signature(raw, secret, signature)
            if kind != 'unauthorize':
                return {'status': 'unsupported'}
            return self.apply_revocation(db, application_id, event, raw, message_id)

    def apply_revocation(self, db, application_id, event, raw, message_id):
        identity = identifier(event.get('from_user_id'), '账号标识')
        affected = event['content'].get('scopes')
        if not isinstance(affected, list) or len(affected) > 256:
            raise ValueError('撤权范围格式无效')
        affected = {identifier(scope, '授权范围') for scope in affected}
        digest = hashlib.sha256(raw).hexdigest()
        matches = self.bound_accounts(db, application_id, identity)
        account = matches[0] if len(matches) == 1 else None
        # Msg-Id is the provider's retry identity. Without it, deduplicate within
        # the current grant, since a new revocation can have an identical body.
        if message_id is not None:
            receipt = 'message:' + hashlib.sha256(message_id.encode('utf-8')).hexdigest()
        else:
            generation = f"{account['id']}:{account.get('grant_version', 0)}" if account else 'unmapped'
            receipt = 'body:' + hashlib.sha256((digest + ':' + generation).encode()).hexdigest()
        previous = db.execute('SELECT body_digest FROM douyin_inbox WHERE application_id=? AND receipt=?',
                              (application_id, receipt)).fetchone()
        if previous:
            if previous['body_digest'] != digest:
                raise ValueError('消息编号与已接收正文不一致')
            return {'status': 'duplicate'}

        account_id = account['id'] if account else ''
        quarantine = ''
        if account is None:
            status = 'unmapped'
            quarantine = protect(json.dumps({'identity': identity, 'scopes': sorted(affected)}, ensure_ascii=False))
        else:
            status = self.invalidate(db, account, affected)
        received_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec='microseconds')
        db.execute('''INSERT INTO douyin_inbox(application_id,receipt,body_digest,identity_digest,status,account_id,received_at,payload)
                      VALUES (?,?,?,?,?,?,?,?)''',
                   (application_id, receipt, digest, identity_digest(identity), status, account_id, received_at, quarantine))
        return {'status': 'received'}

    def bound_accounts(self, db, application_id, identity):
        matches = []
        for row in db.execute("SELECT * FROM records WHERE kind='account'"):
            account = self.store._decode(row)
            if (account.get('platform') == '抖音' and account.get('application_id') == application_id and
                    account.get('external_id') == identity):
                matches.append(account)
        return matches

    def revoked_since(self, db, application_id, identity, since):
        return db.execute('''SELECT 1 FROM douyin_inbox WHERE application_id=? AND identity_digest=?
            AND received_at>=? AND status IN ('revoked','unmapped','inactive') LIMIT 1''',
                          (application_id, identity_digest(identity), since)).fetchone() is not None

    def invalidate(self, db, account, affected):
        account_id = account['id']
        granted = {scope.strip() for scope in account.get('scope', '').split(',') if scope.strip()}
        if affected and granted and not affected.intersection(granted):
            return 'unrelated_scope'
        if account.get('status') != '已授权' and not self.store.secret('token:' + account_id, db=db):
            return 'inactive'
        self.store.secret('token:' + account_id, '', db=db)
        self.store.secret('oauth:' + account_id, '', db=db)
        account.update(status='平台已撤权', scope='', expires_at='', grant_version=account.get('grant_version', 1) + 1)
        self.store.put('account', account, '', account_id, account['version'], db)
        self.core.delivery.cancel(account_id, None, REVOCATION_REASON, db=db)
        self.store.log('抖音官方回调', 'oauth.platform_revoked', account_id, REVOCATION_REASON, db=db)
        return 'revoked'


class WebhookHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def log_message(self, *args):
        pass

    def response(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != CALLBACK_PATH:
            self.response(404, {'error': '回调路径不存在'})
            return
        lengths = self.headers.get_all('Content-Length', [])
        signatures = self.headers.get_all('X-Douyin-Signature', [])
        message_ids = self.headers.get_all('Msg-Id', [])
        if (len(lengths) != 1 or not re.fullmatch('[0-9]{1,6}', lengths[0]) or self.headers.get('Transfer-Encoding')
                or len(signatures) > 1 or len(message_ids) > 1):
            self.response(400, {'error': '回调请求头无效'})
            return
        if self.headers.get_content_type() != 'application/json':
            self.response(415, {'error': '回调需要JSON正文'})
            return
        size = int(lengths[0])
        if not 0 < size <= MAX_BODY:
            self.response(413, {'error': '回调正文大小无效'})
            return
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError('回调正文不完整')
        except (OSError, ValueError):
            self.response(400, {'error': '回调正文不完整'})
            return
        try:
            with self.server.core.gate.operation():
                value = self.server.core.douyin_webhooks.receive(raw, signatures[0] if signatures else None,
                                                                 message_ids[0] if message_ids else None)
        except PermissionError:
            self.response(403, {'error': '回调验证失败'})
            return
        except MaintenanceBusy:
            self.response(503, {'error': '工作台正在维护，请重试'})
            return
        except (ValueError, UnicodeError, RecursionError):
            self.response(400, {'error': '回调格式无效'})
            return
        except Exception:
            self.response(503, {'error': '回调暂未处理，请重试'})
            return
        self.response(200, value)


class DouyinWebhookServer(ThreadingHTTPServer):
    """A fixed loopback socket for an HTTPS reverse proxy, with no management routes."""

    daemon_threads = True

    def __init__(self, core, port):
        self.core = core
        self.requests = threading.BoundedSemaphore(16)
        super().__init__(('127.0.0.1', port), WebhookHandler)

    def process_request(self, request, client_address):
        if not self.requests.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.requests.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.requests.release()
