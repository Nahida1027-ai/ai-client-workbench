import base64
import concurrent.futures
import threading
import unittest
from unittest.mock import patch
from tests import test_http as http_fixture


class FileParsingHTTPTests(unittest.TestCase):
    setUp=http_fixture.HttpSecurityTests.setUp
    tearDown=http_fixture.HttpSecurityTests.tearDown
    request=http_fixture.HttpSecurityTests.request
    setup_owner=http_fixture.HttpSecurityTests.setup_owner

    def test_real_parse_http_authentication_and_account_audit(self):
        self.assertEqual(self.request('/api/knowledge/preview',{})[0],403)
        self.setup_owner()
        _,account=self.request('/api/records/account',{'record':{'name':'知识文件隔离','platform':'B站','business_line':'软件'}})
        data={'account_id':account['id'],'filename':'说明.txt','base64':base64.b64encode('软件使用与安装说明'.encode()).decode()}
        status,result=self.request('/api/knowledge/preview',data)
        self.assertEqual(status,200);self.assertEqual(result['text'],'软件使用与安装说明')
        with self.server.service.store.connect() as db:
            self.assertEqual(db.execute("SELECT account_id FROM audit WHERE action='knowledge.file_preview'").fetchone()[0],account['id'])
        self.assertEqual(self.request('/api/knowledge/preview',data,{'X-CSRF':'invalid'})[0],403)

    def test_session_revoked_during_parse_cannot_receive_text(self):
        self.setup_owner()
        _,account=self.request('/api/records/account',{'record':{'name':'撤回解析测试','platform':'抖音','business_line':'软件'}})
        data={'account_id':account['id'],'filename':'说明.txt','base64':base64.b64encode(b'PRIVATE DOCUMENT CONTENT').decode()}
        started=threading.Event();release=threading.Event()
        def parse(name,encoded):
            started.set();release.wait(timeout=5)
            return {'text':'PRIVATE DOCUMENT CONTENT','filename':name,'characters':24,'sha256':'fixture'}
        with patch('app.knowledge.extract_file',side_effect=parse),concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.request,'/api/knowledge/preview',data)
            try:
                self.assertTrue(started.wait(timeout=3))
                with self.server.auth_lock:self.server.sessions.clear()
            finally:release.set()
            status,result=future.result(timeout=5)
        self.assertEqual(status,403);self.assertNotIn('PRIVATE',str(result))
