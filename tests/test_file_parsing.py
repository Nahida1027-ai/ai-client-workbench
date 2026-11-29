import base64
import concurrent.futures
import ctypes
from ctypes import wintypes
from functools import partial
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from app import file_parsing as parsing
from app.file_protocol import MAX_FILE,MAX_RESPONSE,read_limited,write_all
from app.windows_job import WindowsJob,ExtendedLimits
from app.service import Service
from app.store import Store


class FileParsingTests(unittest.TestCase):
    encoded=base64.b64encode('独立文件解析'.encode()).decode()

    def response(self,text='独立文件解析',**changes):
        result={'text':text,'filename':'test.txt','sha256':hashlib.sha256(base64.b64decode(self.encoded)).hexdigest(),'characters':len(text)}
        result.update(changes)
        return json.dumps({'ok':True,'result':result},ensure_ascii=False).encode()

    def fixture(self,mode):
        return [sys._base_executable,'-I',str(Path(__file__).with_name('file_worker_fixture.py').resolve()),mode]

    def run_fixture(self,mode,timeout=5,job=None,statistics=None):
        processes=[];original=subprocess.Popen
        def launch(*args,**kwargs):
            process=original(*args,**kwargs);processes.append(process);return process
        with patch.object(parsing,'worker_command',return_value=self.fixture(mode)),patch.object(parsing.subprocess,'Popen',side_effect=launch):
            context=patch.object(parsing,'WindowsJob',job) if job else patch.object(parsing,'WindowsJob',WindowsJob)
            with context:
                with self.assertRaises(ValueError) as error:parsing.run_worker(b'{}',timeout=timeout)
        self.assertEqual(len(processes),1)
        self.assertIsNotNone(processes[0].poll())
        self.assertTrue(processes[0].stdin.closed and processes[0].stdout.closed)
        if statistics is not None:
            # fixture() directly starts the base interpreter, so this is the
            # actual busy worker, not a venv launcher or frozen bootloader.
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
            kernel.GetProcessTimes.restype=wintypes.BOOL
            times=[wintypes.FILETIME() for _ in range(4)]
            self.assertTrue(kernel.GetProcessTimes(int(processes[0]._handle),*(ctypes.byref(item) for item in times)))
            statistics['user_seconds']=(times[3].dwLowDateTime+(times[3].dwHighDateTime<<32))/10000000
        self.assertFalse(any(t.name.startswith('file-worker-') for t in threading.enumerate()))
        self.assertNotIn('PRIVATE',str(error.exception))
        return str(error.exception)

    def test_real_large_unicode_and_special_filename_roundtrip(self):
        text='软件说明😀\n'*30000
        encoded=base64.b64encode(text.encode()).decode()
        filename='说明 $() ` " .txt'
        result=parsing.extract_file(filename,encoded)
        self.assertEqual(result['text'],text.strip())
        self.assertEqual(result['characters'],len(text.strip()))
        self.assertEqual(result['filename'],filename)
        self.assertEqual(result['sha256'],hashlib.sha256(text.encode()).hexdigest())
        self.assertNotIn('app.file_extract',sys.modules)

    def test_limits_reject_before_process_and_do_not_run_parser_in_parent(self):
        with patch.object(parsing,'worker_command') as command:
            for name,data in [('x.exe',self.encoded),('x.txt','x'*(4*((MAX_FILE+2)//3)+4)),('x.txt','INVALID'),('x\x00.txt',self.encoded)]:
                with self.assertRaises(ValueError):parsing.extract_file(name,data)
            command.assert_not_called()
        with patch.object(parsing,'WindowsJob',side_effect=OSError('PRIVATE')),patch.object(parsing.subprocess,'Popen') as process:
            with self.assertRaisesRegex(ValueError,'无法建立'):parsing.extract_file('test.txt',self.encoded)
            process.assert_not_called()

    def test_response_binding_and_error_allowlist(self):
        invalid=[self.response(sha256='0'*64),self.response(filename='other.txt'),self.response(characters=True),
            b'{"ok":false,"error":"PRIVATE"}',b'{"ok":true,"result":{}}',b'not-json']
        for payload in invalid:
            with patch.object(parsing,'run_worker',return_value=payload):
                with self.assertRaisesRegex(ValueError,'无效结果'):parsing.extract_file('test.txt',self.encoded)
        error_payload=json.dumps({'ok':False,'error':'文件编码无效'}).encode()
        with patch.object(parsing,'run_worker',return_value=error_payload):
            with self.assertRaisesRegex(ValueError,'文件编码无效'):parsing.extract_file('test.txt',self.encoded)

    def test_real_timeout_output_flood_and_crash_are_bounded_and_reaped(self):
        before=time.monotonic();self.assertIn('超过',self.run_fixture('timeout',timeout=.8))
        self.assertLess(time.monotonic()-before,4)
        for mode in ('flood','crash','bad-hello','wrong-pid'):
            with self.subTest(mode=mode):self.run_fixture(mode)

    def test_real_memory_and_cpu_job_limits(self):
        self.assertIn('超限',self.run_fixture('memory'))
        before=time.monotonic()
        statistics={}
        class Accounting(ctypes.Structure):
            _fields_=[(key,ctypes.c_int64) for key in ('user','kernel','period_user','period_kernel')]+[
                (key,wintypes.DWORD) for key in ('faults','total','active','terminated')]
        class ObservedJob(WindowsJob):
            def close(job):
                try:
                    if job.handle:
                        query=job.kernel.QueryInformationJobObject
                        query.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD,ctypes.c_void_p]
                        query.restype=wintypes.BOOL
                        accounting=Accounting();limits=ExtendedLimits()
                        statistics['accounting_read']=bool(query(job.handle,1,ctypes.byref(accounting),ctypes.sizeof(accounting),None))
                        statistics['limits_read']=bool(query(job.handle,9,ctypes.byref(limits),ctypes.sizeof(limits),None))
                        statistics['terminated_for_limit']=accounting.terminated
                        statistics['cpu_flag']=bool(limits.basic.flags&0x2)
                        statistics['configured_cpu_ticks']=limits.basic.process_time
                finally:super().close()
        job=partial(ObservedJob,cpu_seconds=1)
        # Windows periodically checks accumulated USER CPU time, not wall time:
        # https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information
        # Keep the 1-second CPU budget, allow scheduling time, and require the
        # real worker's measured CPU consumption to confirm the intended limit.
        self.assertIn('超限',self.run_fixture('cpu',timeout=20,job=job,statistics=statistics))
        self.assertTrue(statistics['accounting_read']);self.assertTrue(statistics['limits_read'])
        self.assertTrue(statistics['cpu_flag']);self.assertEqual(statistics['configured_cpu_ticks'],10000000)
        self.assertEqual(statistics['terminated_for_limit'],1)
        self.assertGreaterEqual(statistics['user_seconds'],1)
        self.assertLess(time.monotonic()-before,20)

    def assert_process_ended(self,pid):
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
        kernel.TerminateProcess.argtypes=[wintypes.HANDLE,wintypes.UINT];kernel.TerminateProcess.restype=wintypes.BOOL
        kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
        handle=kernel.OpenProcess(0x100000|0x1000|0x1,False,pid)
        if not handle:return
        try:
            state=kernel.WaitForSingleObject(handle,2000)
            if state!=0:kernel.TerminateProcess(handle,31) # Only our exact owned fixture PID.
            self.assertEqual(state,0,'Owned descendant survived job closure')
        finally:kernel.CloseHandle(handle)

    def test_real_process_count_limit_and_descendant_cleanup(self):
        with patch.object(parsing,'worker_command',return_value=self.fixture('child-limit')):
            result=json.loads(parsing.run_worker(b'{}',timeout=5))
        self.assertTrue(result['third_process_blocked'])
        self.assert_process_ended(result['child_pid'])

    def test_os_kills_owned_child_after_abrupt_parent_exit(self):
        command=[sys._base_executable,'-I',str(Path(__file__).with_name('job_parent_fixture.py').resolve())]
        with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as host:
            value=json.loads(host.stdout.readline(256))
            host.stdin.write(b'x');host.stdin.flush()
            self.assertEqual(host.wait(timeout=5),23)
            self.assert_process_ended(value['child_pid'])

    def test_two_concurrent_slots_and_release_after_invalid_response(self):
        entered=threading.Barrier(3);release=threading.Event()
        def slow(request):entered.wait(timeout=3);release.wait(timeout=3);return self.response()
        with patch.object(parsing,'run_worker',side_effect=slow),concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(parsing.extract_file,'test.txt',self.encoded) for _ in range(2)]
            try:
                entered.wait(timeout=3)
                with self.assertRaisesRegex(ValueError,'两个文件'):parsing.extract_file('test.txt',self.encoded)
            finally:release.set()
            for future in futures:self.assertEqual(future.result()['text'],'独立文件解析')
        with patch.object(parsing,'run_worker',return_value=b'bad'):
            with self.assertRaises(ValueError):parsing.extract_file('test.txt',self.encoded)
        self.assertEqual(parsing.extract_file('test.txt',self.encoded)['text'],'独立文件解析')

    def test_pipe_short_reads_and_writes_preserve_bytes(self):
        class ShortReader(io.BytesIO):
            def read(self,n):return super().read(min(n,3))
        class ShortWriter(io.BytesIO):
            def write(self,data):return super().write(data[:2])
        self.assertEqual(read_limited(ShortReader(b'1234567'),5),b'123456')
        writer=ShortWriter();write_all(writer,b'abcdefgh');self.assertEqual(writer.getvalue(),b'abcdefgh')

    def test_environment_has_no_credentials_proxy_or_python_injection(self):
        with patch.dict(os.environ,{'MODEL_KEY':'PRIVATE','HTTPS_PROXY':'PRIVATE','PYTHONPATH':'PRIVATE','PYTHONSTARTUP':'PRIVATE'}):
            env=parsing.worker_environment()
        self.assertFalse({'MODEL_KEY','HTTPS_PROXY','PYTHONPATH','PYTHONSTARTUP'}&set(env))

    def test_utf16_entities_and_multi_page_blank_pdf_rejected(self):
        xml='<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a [<!ENTITY x "PRIVATE">]><a>&x;</a>'
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:archive.writestr('word/document.xml',xml.encode('utf-16'))
        with self.assertRaisesRegex(ValueError,'实体声明'):parsing.extract_file('x.docx',base64.b64encode(data.getvalue()).decode())
        from pypdf import PdfWriter
        pdf=PdfWriter()
        for _ in range(8):pdf.add_blank_page(200,200)
        data=io.BytesIO();pdf.write(data)
        with self.assertRaisesRegex(ValueError,'OCR'):parsing.extract_file('blank.pdf',base64.b64encode(data.getvalue()).decode())

    def test_permission_rechecked_after_parse_and_audit_scoped(self):
        with tempfile.TemporaryDirectory() as folder:
            svc=Service(Store(folder));owner=svc.create_user({'name':'owner','password':'parsing-test-password'})
            account=svc.save(owner,'account',{'name':'知识测试','platform':'B站','business_line':'软件'})
            member=svc.create_user({'name':'knowledge','password':'parsing-test-password','role':'知识管理员','accounts':[account['id']]},owner)
            data={'account_id':account['id'],'filename':'test.txt','base64':self.encoded}
            def revoke(name,encoded):
                with svc.store.connect() as db:db.execute('UPDATE users SET accounts=? WHERE id=?',('[]',member['id']))
                return json.loads(self.response())['result']
            with patch('app.knowledge.extract_file',side_effect=revoke):
                with self.assertRaises(PermissionError):svc.knowledge.preview(member,data)
            with svc.store.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='knowledge.file_preview'").fetchone()[0],0)
            result=svc.knowledge.preview(owner,data);self.assertGreater(result['chunks'],0)
            with svc.store.connect() as db:self.assertEqual(db.execute("SELECT account_id FROM audit WHERE action='knowledge.file_preview'").fetchone()[0],account['id'])
