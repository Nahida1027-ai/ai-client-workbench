"""Bounded Windows worker transport for all knowledge-file extraction."""
import base64
import hashlib
import json
import os
from pathlib import Path,PurePath
import subprocess
import sys
import tempfile
import threading
import time
from .file_protocol import (ERRORS,MAX_FILE,MAX_REQUEST,MAX_RESPONSE,MAX_CHARACTERS,
    WALL_SECONDS,PROCESS_MEMORY,JOB_MEMORY,read_limited,write_all)
from .windows_job import WindowsJob

SLOTS=threading.BoundedSemaphore(2)


def worker_command():
    if getattr(sys,'frozen',False):return [sys.executable,'--file-worker']
    return [sys.executable,'-I',str(Path(__file__).resolve().with_name('file_worker.py'))]


def worker_environment():
    # Explicit allowlist: no tokens, model configuration, Python injection or
    # proxy credentials are forwarded. This does not restrict filesystem rights.
    allowed={'systemroot','windir','systemdrive','temp','tmp'}
    result={k:v for k,v in os.environ.items() if k.lower() in allowed}
    if getattr(sys,'frozen',False):result['PYINSTALLER_RESET_ENVIRONMENT']='1'
    return result


def run_worker(request,timeout=WALL_SECONDS):
    proc=None;job=None;threads=[];ready=threading.Event();done=threading.Event()
    state={};failed=threading.Event();deadline=time.monotonic()+timeout
    try:
        job=WindowsJob(PROCESS_MEMORY,JOB_MEMORY)
        proc=subprocess.Popen(worker_command(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,close_fds=True,env=worker_environment(),cwd=tempfile.gettempdir(),
            creationflags=subprocess.CREATE_NO_WINDOW,bufsize=0)
        job.attach(int(proc._handle))
        def read():
            try:
                line=proc.stdout.readline(257)
                if len(line)>256 or not line.endswith(b'\n'):raise ValueError()
                hello=json.loads(line)
                if not isinstance(hello,dict) or set(hello)!={'protocol','pid'} or type(hello['protocol']) is not int or hello['protocol']!=1:raise ValueError()
                state['hello']=hello;ready.set()
                payload=read_limited(proc.stdout,MAX_RESPONSE)
                if len(payload)>MAX_RESPONSE:raise ValueError()
                state['payload']=payload
            except Exception:failed.set()
            finally:ready.set();done.set()
        reader=threading.Thread(target=read,daemon=True,name='file-worker-output');threads.append(reader);reader.start()
        if not ready.wait(max(0,deadline-time.monotonic())):raise TimeoutError()
        if failed.is_set() or 'hello' not in state:raise ValueError('文件解析进程返回无效结果')
        expected=[sys.executable,getattr(sys,'_base_executable',sys.executable)]
        job.attach_worker(state['hello']['pid'],proc,expected)
        def write():
            try:write_all(proc.stdin,request);proc.stdin.close()
            except (OSError,ValueError):failed.set()
        writer=threading.Thread(target=write,daemon=True,name='file-worker-input');threads.append(writer);writer.start()
        while not done.wait(.025):
            if failed.is_set():raise ValueError('文件解析进程未能完成，请检查格式或转换为纯文本')
            if time.monotonic()>=deadline:raise TimeoutError()
        if failed.is_set():raise ValueError('文件解析进程未能完成，请检查格式或转换为纯文本')
        proc.wait(timeout=max(.001,deadline-time.monotonic()))
        if proc.returncode!=0:raise ValueError('文件解析进程超限或异常退出，请转换为纯文本后重试')
        return state['payload']
    except (TimeoutError,subprocess.TimeoutExpired):
        raise ValueError('文件解析超过30秒，已结束解析进程，请转换为纯文本后重试') from None
    except OSError:
        raise ValueError('无法建立受限文件解析进程，请检查本机环境后重试') from None
    finally:
        if job:job.close() # Kills both the bootloader and any worker descendants.
        if proc:
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=5)
            for thread in threads:thread.join(timeout=5)
            for stream in (proc.stdin,proc.stdout):
                if stream and not stream.closed:stream.close()


def extract_file(filename,encoded):
    if not isinstance(filename,str) or not 1<=len(filename)<=255 or '\x00' in filename:
        raise ValueError('文件名称无效或超过255字')
    filename=PurePath(filename).name
    if PurePath(filename).suffix.lower() not in ('.txt','.md','.docx','.pdf'):
        raise ValueError('仅支持 TXT、Markdown、DOCX 和文字型PDF')
    if not isinstance(encoded,str) or len(encoded)>((MAX_FILE+2)//3)*4:
        raise ValueError('知识文件需在1字节至5MB之间')
    if not SLOTS.acquire(blocking=False):raise ValueError('已有两个文件正在解析，请稍后重试')
    try:
        try:raw=base64.b64decode(encoded,validate=True)
        except (ValueError,TypeError):raise ValueError('文件编码无效') from None
        if not raw or len(raw)>MAX_FILE:raise ValueError('知识文件需在1字节至5MB之间')
        digest=hashlib.sha256(raw).hexdigest()
        request=json.dumps({'filename':filename,'base64':encoded},ensure_ascii=True).encode('ascii')
        if len(request)>MAX_REQUEST:raise ValueError('知识文件需在1字节至5MB之间')
        payload=run_worker(request)
        try:
            value=json.loads(payload)
            if not isinstance(value,dict) or type(value.get('ok')) is not bool:raise ValueError()
            if not value['ok']:
                if set(value)!={'ok','error'} or value['error'] not in ERRORS:raise ValueError()
                error=value['error'];result=None
            else:
                if set(value)!={'ok','result'}:raise ValueError()
                result=value['result'];error=None
                if not isinstance(result,dict) or set(result)!={'text','filename','sha256','characters'}:raise ValueError()
                if not isinstance(result['text'],str) or not 1<=len(result['text'])<=MAX_CHARACTERS:raise ValueError()
                if result['filename']!=filename or result['sha256']!=digest or type(result['characters']) is not int or result['characters']!=len(result['text']):raise ValueError()
        except (ValueError,TypeError,KeyError):raise ValueError('文件解析进程返回无效结果') from None
        if error:raise ValueError(error)
        return result
    finally:SLOTS.release()
