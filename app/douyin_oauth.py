"""Official Douyin website-app authorization and access-token refresh."""

import datetime as dt
import json
import secrets
from urllib.parse import parse_qs, urlencode, urlparse

from .security import remote_json


AUTHORIZE_URL = 'https://open.douyin.com/platform/oauth/connect/'
TOKEN_URL = 'https://open.douyin.com/oauth/access_token/'
REFRESH_URL = 'https://open.douyin.com/oauth/refresh_token/'


def utc_now():
    return dt.datetime.now(dt.timezone.utc)


def expiry(start, seconds):
    try:
        if isinstance(seconds, str) and seconds.isdecimal():
            seconds = int(seconds)
        if type(seconds) is not int or seconds <= 0:
            raise ValueError()
        return start + dt.timedelta(seconds=seconds)
    except (OverflowError, ValueError):
        raise ValueError('平台凭证有效期无效，请核对应用授权') from None


def timestamp(value):
    try:
        result = dt.datetime.fromisoformat(value)
        if result.utcoffset() is not None:
            return result
    except (TypeError, ValueError):
        pass
    raise ValueError('本地授权期限缺失，请重新发起官方授权')


def credential_text(value, message):
    if not isinstance(value, str) or not value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(message)
    return value


def scopes(value):
    if not isinstance(value, str):
        raise ValueError('授权范围无效')
    return {part.strip() for part in value.split(',') if part.strip()}


def token_data(response):
    data = response.get('data') if isinstance(response, dict) else None
    if isinstance(data, dict) and str(data.get('error_code')) == '10010':
        raise ValueError('抖音续期凭证已过期，请重新发起官方授权')
    if not isinstance(data, dict) or str(data.get('error_code')) != '0':
        raise ValueError('抖音未返回有效授权，请核对平台账号、应用和权限')
    return data


def binding(account):
    return tuple(account.get(key) for key in ('platform', 'status', 'external_id', 'application_id', 'grant_version'))


class DouyinOAuth:
    def __init__(self, core):
        self.core = core
        self.store = core.store
        self.refreshing = set()

    def owner_account(self, user, account_id):
        if not isinstance(account_id, str) or not account_id:
            raise ValueError('请选择抖音经营账号')
        owner = self.core.current_user(user['id'])
        self.core.owner(owner)
        account = self.core.get(owner, account_id)
        if account['kind'] != 'account' or account['platform'] != '抖音':
            raise ValueError('请选择抖音经营账号')
        return owner, account

    def ensure_unique_binding(self, db, account_id, application_id, identity):
        for row in db.execute("SELECT * FROM records WHERE kind='account' AND id<>?", (account_id,)):
            account = self.store._decode(row)
            if (account.get('platform') == '抖音' and account.get('application_id') == application_id and
                    account.get('external_id') == identity):
                raise ValueError('该抖音账号已在此应用下登记，请使用已有账号记录')

    def start(self, user, account_id, data):
        redirect = credential_text(data.get('redirect_uri'), '请填写控制台登记的HTTPS回调地址')
        target = urlparse(redirect)
        if target.scheme != 'https' or not target.hostname or target.query or target.username or target.password or target.fragment:
            raise ValueError('回调须为控制台登记的HTTPS地址，不能带查询参数或片段')
        client_key = credential_text(data.get('client_key'), '请填写应用Client Key')
        client_secret = credential_text(data.get('client_secret'), '请填写应用Client Secret')
        requested = scopes(data.get('scope'))
        if not requested:
            raise ValueError('请填写已批准的授权范围')
        scope = ','.join(sorted(requested))
        state = secrets.token_urlsafe(32)
        with self.store.lock, self.store.connect() as db:
            owner, _ = self.owner_account(user, account_id)
            pending = {'client_key': client_key, 'client_secret': client_secret, 'redirect_uri': redirect,
                       'scope': scope, 'state': state, 'created_at': utc_now().isoformat(timespec='microseconds'),
                       'owner_id': owner['id']}
            self.store.secret('oauth:' + account_id, json.dumps(pending), db=db)
            self.store.log(owner, 'oauth.started', account_id, db=db)
        parameters = {'client_key': client_key, 'scope': scope, 'response_type': 'code', 'redirect_uri': redirect, 'state': state}
        return {'url': AUTHORIZE_URL + '?' + urlencode(parameters),
                'instruction': '授权后，将正式HTTPS回调收到的完整URL粘贴回来。'}

    def finish(self, user, account_id, data, request=remote_json):
        with self.store.lock, self.store.connect() as db:
            owner, account = self.owner_account(user, account_id)
            pending_key = 'oauth:' + account_id
            token_key = 'token:' + account_id
            pending = json.loads(self.store.secret(pending_key, db=db) or '{}')
            started = utc_now()
            if pending.get('owner_id') != owner['id']:
                raise ValueError('授权请求不存在或已过期，请重新发起')
            age = (started - timestamp(pending.get('created_at'))).total_seconds()
            if not 0 <= age <= 600:
                raise ValueError('授权请求不存在或已过期，请重新发起')
            callback = urlparse(credential_text(data.get('callback_url'), '请填写正式回调地址'))
            expected = urlparse(pending['redirect_uri'])
            parameters = parse_qs(callback.query, keep_blank_values=True)
            states = parameters.get('state', [])
            valid_state = len(states) == 1 and secrets.compare_digest(states[0].encode(), pending['state'].encode())
            actual_address = (callback.scheme, callback.netloc, callback.path, callback.params, callback.fragment)
            expected_address = (expected.scheme, expected.netloc, expected.path, expected.params, expected.fragment)
            if actual_address != expected_address or not valid_state:
                raise ValueError('授权回调地址或state不匹配')
            codes = parameters.get('code', [])
            if len(codes) != 1 or not codes[0]:
                raise ValueError('回调须包含唯一的授权码')
            marker = json.dumps({'exchanging': pending['state']})
            self.store.secret(pending_key, marker, db=db)

        try:
            response = request(TOKEN_URL, {'client_key': pending['client_key'], 'client_secret': pending['client_secret'],
                                           'code': codes[0], 'grant_type': 'authorization_code'}, form=True)
            token = token_data(response)
            identity = credential_text(token.get('open_id'), '抖音未返回有效账号标识')
            if account.get('external_id') and account['external_id'] != identity:
                raise ValueError('返回账号与登记的经营账号ID不同，已拒绝绑定')
            scope = scopes(token.get('scope')) & scopes(pending['scope'])
            if not scope:
                raise ValueError('抖音未授予本次申请的权限')
            access_expiry = expiry(started, token.get('expires_in'))
            saved_token = self.saved_token(token, identity, pending['client_key'], scope, started)
            with self.store.lock, self.store.connect() as db:
                owner, current = self.owner_account(user, account_id)
                if binding(current) != binding(account) or self.store.secret(pending_key, db=db) != marker:
                    raise ValueError('账号授权或回调请求已改变，请重新确认')
                if self.core.douyin_webhooks.revoked_since(db, pending['client_key'], identity, pending['created_at']):
                    raise ValueError('本次授权期间收到平台撤权通知，请重新发起官方授权')
                self.ensure_unique_binding(db, account_id, pending['client_key'], identity)
                current.update(status='已授权', external_id=identity, application_id=pending['client_key'],
                               scope=saved_token['scope'], expires_at=access_expiry.isoformat(timespec='seconds'),
                               grant_version=current.get('grant_version', 1) + 1)
                self.store.secret(token_key, json.dumps(saved_token), db=db)
                self.store.secret(pending_key, '', db=db)
                saved = self.store.put('account', current, '', account_id, current['version'], db)
                self.core.delivery.cancel(account_id, None, '账号已重新授权，请核对授权及发送条件', db=db)
                self.store.log(owner, 'oauth.completed', account_id, db=db)
                return saved
        finally:
            with self.store.lock, self.store.connect() as db:
                if self.store.secret(pending_key, db=db) == marker:
                    self.store.secret(pending_key, '', db=db)

    def saved_token(self, token, identity, client_key, scope, started, previous=None):
        access = credential_text(token.get('access_token'), '抖音未返回有效调用凭证')
        value = {'client_key': client_key, 'open_id': identity, 'access_token': access,
                 'scope': ','.join(sorted(scope)), 'obtained_at': started.isoformat(timespec='seconds')}
        if previous is None:
            refresh = token.get('refresh_token')
            if refresh:
                value['refresh_token'] = credential_text(refresh, '抖音返回的续期凭证无效')
                value['refresh_deadline_at'] = expiry(started, token.get('refresh_expires_in')).isoformat(timespec='seconds')
        else:
            deadline = self.refresh_deadline(previous)
            if 'refresh_expires_in' in token:
                deadline = min(deadline, expiry(started, token['refresh_expires_in']))
            refresh = token.get('refresh_token', previous['refresh_token'])
            value['refresh_token'] = credential_text(refresh, '抖音返回的续期凭证无效')
            value['refresh_deadline_at'] = deadline.isoformat(timespec='seconds')
        return value

    def refresh_deadline(self, credential):
        if credential.get('refresh_deadline_at'):
            return timestamp(credential['refresh_deadline_at'])
        return expiry(timestamp(credential.get('obtained_at')), credential.get('refresh_expires_in'))

    def refresh(self, user, account_id):
        with self.store.lock, self.store.connect() as db:
            _, account = self.owner_account(user, account_id)
            token_key = 'token:' + account_id
            if account_id in self.refreshing:
                raise ValueError('该账号正在刷新授权，请稍后查看结果')
            raw = self.store.secret(token_key, db=db)
            credential = json.loads(raw or '{}')
            client_key = account.get('application_id')
            identity = account.get('external_id')
            if (account.get('status') != '已授权' or not client_key or not identity or
                    client_key != credential.get('client_key') or identity != credential.get('open_id')):
                raise ValueError('此账号缺少可核对的抖音授权，请重新发起官方授权')
            self.ensure_unique_binding(db, account_id, client_key, identity)
            refresh_token = credential_text(credential.get('refresh_token'), '续期凭证缺失，请重新发起官方授权')
            started = utc_now()
            if self.refresh_deadline(credential) <= started:
                raise ValueError('抖音续期凭证已过期，请重新发起官方授权')
            self.refreshing.add(account_id)

        try:
            response = remote_json(REFRESH_URL, {'client_key': client_key, 'grant_type': 'refresh_token',
                                                'refresh_token': refresh_token}, form=True)
            token = token_data(response)
            if token.get('open_id') != identity:
                raise ValueError('抖音返回账号与当前授权不匹配')
            prior_scope = scopes(account.get('scope')) & scopes(credential.get('scope'))
            scope = scopes(token.get('scope')) & prior_scope
            saved_token = self.saved_token(token, identity, client_key, scope, started, credential)
            access_expiry = expiry(started, token.get('expires_in'))
            with self.store.lock, self.store.connect() as db:
                owner, current = self.owner_account(user, account_id)
                if binding(current) != binding(account) or self.store.secret(token_key, db=db) != raw:
                    raise ValueError('账号授权在刷新期间已改变，请核对当前账号状态')
                current.update(scope=saved_token['scope'], expires_at=access_expiry.isoformat(timespec='seconds') if scope else '')
                if not scope:
                    current['status'] = '需要重新授权'
                narrowed = scope != scopes(account.get('scope'))
                if narrowed:
                    current['grant_version'] = current.get('grant_version', 1) + 1
                self.store.secret(token_key, json.dumps(saved_token) if scope else '', db=db)
                saved = self.store.put('account', current, '', account_id, current['version'], db)
                if narrowed:
                    self.core.delivery.cancel(account_id, None, '抖音授权范围已缩减，请重新审核发送', db=db)
                self.store.log(owner, 'oauth.refreshed', account_id, db=db)
                return saved
        finally:
            with self.store.lock:
                self.refreshing.discard(account_id)
