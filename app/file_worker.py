"""Content-only worker. No Store, account, model or server initialization."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.file_protocol import ERRORS,MAX_REQUEST,MAX_RESPONSE,read_limited,write_all


def binary_stream(name,code,flags):
    stream=getattr(sys,name,None)
    if stream is not None:return stream.buffer
    # A PyInstaller windowed executable has None for Python standard streams;
    # the inherited Windows pipe handles must be opened explicitly.
    import msvcrt
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetStdHandle.argtypes=[wintypes.DWORD];kernel.GetStdHandle.restype=wintypes.HANDLE
    handle=kernel.GetStdHandle(code & 0xffffffff)
    if handle in (None,ctypes.c_void_p(-1).value):raise OSError('Missing worker pipe')
    fd=msvcrt.open_osfhandle(int(handle),flags|os.O_BINARY)
    return os.fdopen(fd,'rb' if flags==os.O_RDONLY else 'wb',buffering=0)


def main():
    incoming=binary_stream('stdin',-10,os.O_RDONLY)
    outgoing=binary_stream('stdout',-11,os.O_WRONLY)
    sys.stderr=open(os.devnull,'w',encoding='utf8')
    write_all(outgoing,json.dumps({'protocol':1,'pid':os.getpid()}).encode()+b'\n');outgoing.flush()
    # Parent attaches this actual process to the bounded job BEFORE sending
    # bytes. No parser library or untrusted document runs during the handshake.
    raw=read_limited(incoming,MAX_REQUEST)
    try:
        if len(raw)>MAX_REQUEST:raise ValueError()
        data=json.loads(raw.decode('utf8'))
        if not isinstance(data,dict) or set(data)!={'filename','base64'}:raise ValueError()
        from app.file_extract import extract_file
        result=extract_file(data['filename'],data['base64'])
        response={'ok':True,'result':result}
    except Exception as exc:
        message=str(exc) if isinstance(exc,ValueError) and str(exc) in ERRORS else '文件无法解析，请检查格式或转换为纯文本'
        response={'ok':False,'error':message}
    payload=json.dumps(response,ensure_ascii=False).encode('utf8')
    if len(payload)>MAX_RESPONSE:return 2
    write_all(outgoing,payload);outgoing.flush()
    return 0


if __name__=='__main__':raise SystemExit(main())
