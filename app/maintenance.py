import contextlib
import threading


class MaintenanceBusy(ValueError):
    pass


class MaintenanceGate:
    """Drain active operations before a restore; reject new work while maintenance runs."""
    def __init__(self):
        self.condition=threading.Condition();self.active=0;self.maintenance=False

    @contextlib.contextmanager
    def operation(self):
        with self.condition:
            if self.maintenance:raise MaintenanceBusy('正在恢复数据，请稍后重新登录')
            self.active+=1
        try:yield
        finally:
            with self.condition:
                self.active-=1;self.condition.notify_all()

    @contextlib.contextmanager
    def exclusive(self):
        with self.condition:
            if self.maintenance:raise ValueError('已有维护任务正在进行')
            self.maintenance=True
            if not self.condition.wait_for(lambda:self.active==0,timeout=10):
                self.maintenance=False;self.condition.notify_all()
                raise ValueError('仍有任务在处理，请等待任务结束后重新恢复')
        try:yield
        finally:
            with self.condition:
                self.maintenance=False;self.condition.notify_all()
