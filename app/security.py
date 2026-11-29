"""Password hashing, Windows-bound secret protection, and strict outbound requests."""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import json
import secrets
import urllib.request
import urllib.error
from urllib.parse import urlparse


def password_hash(password, salt=None):
    if not isinstance(password,str):raise ValueError('密码须为文本')
    if len(password) < 10:
        raise ValueError('密码至少10位')
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 310000).hex()
    return salt + ':' + digest


def password_verify(password, encoded):
    try:
        return hmac.compare_digest(password_hash(password, encoded.split(':')[0]), encoded)
    except (ValueError, TypeError):
        return False


class Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_byte))]


def _crypt(value, encrypt):
    data = value.encode() if encrypt else base64.b64decode(value)
    buf = ctypes.create_string_buffer(data)
    inp = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    out = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if encrypt:
        ok = crypt.CryptProtectData(ctypes.byref(inp), None, None, None, None, 1, ctypes.byref(out))
    else:
        ok = crypt.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 1, ctypes.byref(out))
    if not ok:
        raise OSError('无法加解密本机数据，请使用原Windows用户打开')
    try:
        result = ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel.LocalFree(out.pbData)
    return base64.b64encode(result).decode() if encrypt else result.decode()


def protect(value):
    return _crypt(value, True)


def unprotect(value):
    return _crypt(value, False)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('远程接口重定向已阻止，请填写最终HTTPS地址')


def remote_json(url, body=None, headers=None, form=False):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('远程服务必须使用不包含用户名密码的HTTPS地址')
    raw = None
    headers = dict(headers or {})
    if body is not None:
        from urllib.parse import urlencode
        raw = urlencode(body).encode() if form else json.dumps(body, ensure_ascii=False).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded' if form else 'application/json'
    req = urllib.request.Request(url, data=raw, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=40) as response:
            data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError('远程响应超过4MB')
        return json.loads(data)
    except urllib.error.HTTPError as exc:
        # Do not expose URLs, token-bearing request headers or arbitrary provider bodies.
        raise ValueError(f'远程接口返回 HTTP {exc.code}，请检查服务配置和授权') from None
    except urllib.error.URLError:
        raise ValueError('无法连接远程服务，请检查网络、证书和地址') from None
