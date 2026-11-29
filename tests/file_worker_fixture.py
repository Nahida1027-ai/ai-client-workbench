"""Synthetic hostile worker behavior for transport tests; never bundled."""
import json
import os
import sys
import time
import subprocess

mode=sys.argv[1]
if mode=='bad-hello':
    sys.stdout.buffer.write(b'x'*400);sys.stdout.buffer.flush()
else:
    pid=os.getppid() if mode=='wrong-pid' else os.getpid()
    print(json.dumps({'protocol':1,'pid':pid}),flush=True)
sys.stdin.buffer.read()
if mode=='timeout':time.sleep(60)
elif mode=='flood':
    for _ in range(90):sys.stdout.buffer.write(b'x'*65536);sys.stdout.buffer.flush()
elif mode=='memory':
    blocks=[]
    try:
        for _ in range(100):blocks.append(bytearray(8*1024*1024))
    except MemoryError:raise SystemExit(7)
    raise SystemExit(8)
elif mode=='cpu':
    while True:pass
elif mode=='crash':
    sys.stderr.write('PRIVATE FILE TEXT AND SYSTEM PATH MUST NOT ESCAPE\n')
    raise SystemExit(9)
elif mode=='child-limit':
    command=[sys.executable,'-I','-c','import time; time.sleep(30)']
    child=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
    blocked=False
    try:
        other=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
    except OSError:blocked=True
    else:other.kill();other.wait()
    print(json.dumps({'child_pid':child.pid,'third_process_blocked':blocked}),flush=True)
