"""Resource limits for owned Windows child processes, not an OS access sandbox."""
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path


class BasicLimits(ctypes.Structure):
    _fields_ = [('process_time',ctypes.c_int64),('job_time',ctypes.c_int64),
        ('flags',w.DWORD),('min_working',ctypes.c_size_t),('max_working',ctypes.c_size_t),
        ('active_processes',w.DWORD),('affinity',ctypes.c_size_t),
        ('priority',w.DWORD),('scheduling',w.DWORD)]


class IOCounters(ctypes.Structure):
    _fields_ = [(name,ctypes.c_uint64) for name in
        ('read_operations','write_operations','other_operations','read_bytes','write_bytes','other_bytes')]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic',BasicLimits),('io',IOCounters),('process_memory',ctypes.c_size_t),
        ('job_memory',ctypes.c_size_t),('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]


class ProcessEntry(ctypes.Structure):
    _fields_ = [('size',w.DWORD),('usage',w.DWORD),('pid',w.DWORD),('heap',ctypes.c_size_t),
        ('module',w.DWORD),('threads',w.DWORD),('parent',w.DWORD),
        ('priority',w.LONG),('flags',w.DWORD),('exe',w.WCHAR*260)]


class WindowsJob:
    def __init__(self,process_memory,job_memory,processes=2,cpu_seconds=20):
        if os.name!='nt':raise OSError('Windows worker limits unavailable')
        self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        self.handle=None
        signatures={
            'CreateJobObjectW':([ctypes.c_void_p,w.LPCWSTR],w.HANDLE),
            'SetInformationJobObject':([w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD],w.BOOL),
            'AssignProcessToJobObject':([w.HANDLE,w.HANDLE],w.BOOL),
            'IsProcessInJob':([w.HANDLE,w.HANDLE,ctypes.POINTER(w.BOOL)],w.BOOL),
            'CloseHandle':([w.HANDLE],w.BOOL),
            'OpenProcess':([w.DWORD,w.BOOL,w.DWORD],w.HANDLE),
            'QueryFullProcessImageNameW':([w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)],w.BOOL),
            'GetProcessTimes':([w.HANDLE]+[ctypes.POINTER(w.FILETIME)]*4,w.BOOL),
            'CreateToolhelp32Snapshot':([w.DWORD,w.DWORD],w.HANDLE),
            'Process32FirstW':([w.HANDLE,ctypes.POINTER(ProcessEntry)],w.BOOL),
            'Process32NextW':([w.HANDLE,ctypes.POINTER(ProcessEntry)],w.BOOL),
        }
        for name,(args,result) in signatures.items():
            fn=getattr(self.kernel,name);fn.argtypes=args;fn.restype=result
        self.handle=self.kernel.CreateJobObjectW(None,None)
        if not self.handle:raise OSError('Cannot create worker job')
        limits=ExtendedLimits()
        # PROCESS_TIME | ACTIVE_PROCESS | PROCESS_MEMORY | JOB_MEMORY | KILL_ON_JOB_CLOSE
        limits.basic.flags=0x2|0x8|0x100|0x200|0x2000
        limits.basic.process_time=cpu_seconds*10000000
        limits.basic.active_processes=processes
        limits.process_memory=process_memory;limits.job_memory=job_memory
        if not self.kernel.SetInformationJobObject(self.handle,9,ctypes.byref(limits),ctypes.sizeof(limits)):
            self.close();raise OSError('Cannot enforce worker limits')

    def attach(self,handle):
        inside=w.BOOL()
        if not self.kernel.IsProcessInJob(handle,self.handle,ctypes.byref(inside)):
            raise OSError('Cannot inspect worker job')
        if not inside.value and not self.kernel.AssignProcessToJobObject(self.handle,handle):
            raise OSError('Cannot attach owned worker')

    def _created(self,handle):
        times=[w.FILETIME() for _ in range(4)]
        if not self.kernel.GetProcessTimes(handle,*(ctypes.byref(t) for t in times)):
            raise OSError('Cannot verify worker creation')
        return times[0].dwLowDateTime+(times[0].dwHighDateTime<<32)

    def _parents(self):
        snapshot=self.kernel.CreateToolhelp32Snapshot(2,0)
        if snapshot in (None,ctypes.c_void_p(-1).value):raise OSError('Cannot inspect child ancestry')
        try:
            item=ProcessEntry();item.size=ctypes.sizeof(item);result={}
            if not self.kernel.Process32FirstW(snapshot,ctypes.byref(item)):
                raise OSError('Cannot inspect child ancestry')
            while True:
                result[item.pid]=item.parent
                if not self.kernel.Process32NextW(snapshot,ctypes.byref(item)):break
            return result
        finally:self.kernel.CloseHandle(snapshot)

    def attach_worker(self,pid,parent,expected_images):
        # The venv launcher and the one-file bootloader can each have a second
        # process before the parent is assigned. Verify that actual interpreter
        # too, before the caller releases ANY document bytes through stdin.
        if type(pid) is not int or pid<=0 or parent.poll() is not None:
            raise OSError('Invalid owned worker')
        handle=self.kernel.OpenProcess(0x100|0x1|0x1000|0x100000,False,pid)
        if not handle:raise OSError('Cannot open owned worker')
        try:
            parents=self._parents();ancestor=pid
            for _ in range(4):
                if ancestor==parent.pid:break
                ancestor=parents.get(ancestor,0)
            if ancestor!=parent.pid or self._created(handle)<self._created(int(parent._handle)):
                raise OSError('Unexpected worker ancestry')
            image=ctypes.create_unicode_buffer(32768);size=w.DWORD(len(image))
            if not self.kernel.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(size)):
                raise OSError('Cannot verify worker executable')
            normal=lambda path:os.path.normcase(str(Path(path).resolve()))
            if normal(image.value) not in {normal(path) for path in expected_images}:
                raise OSError('Unexpected worker executable')
            self.attach(handle)
        finally:self.kernel.CloseHandle(handle)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle);self.handle=None

    def __enter__(self):return self
    def __exit__(self,*args):self.close()
