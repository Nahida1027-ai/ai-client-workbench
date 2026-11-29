"""Owned process tree used to prove OS cleanup after abrupt parent exit."""
import json
from pathlib import Path
import subprocess
import sys
import os
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.windows_job import WindowsJob

job=WindowsJob(64*1024*1024,96*1024*1024)
child=subprocess.Popen([sys._base_executable,'-I','-c','import time; time.sleep(30)'],
    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
job.attach(int(child._handle))
print(json.dumps({'child_pid':child.pid}),flush=True)
sys.stdin.buffer.read(1)
os._exit(23) # Deliberately skip Python finally/close; Windows must close the job.
