"""Isolated forced-stop fixture. Never accepts a normal application data directory."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
root=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(root))
from app.store import Store
from app.service import Service

if __name__=='__main__':
    folder=Path(sys.argv[1]).resolve()
    if folder.parent!=Path(tempfile.gettempdir()).resolve() or not folder.name.startswith('recovery-crash-'):raise ValueError('Only a named disposable recovery fixture is accepted')
    svc=Service(Store(folder));user=svc.authenticate('owner','restore-test-password');copy=svc.backups.copy_database
    if sys.argv[2]=='--backup':
        def stop_backup(status,remaining,total):
            if remaining:
                (folder/'backup-started.txt').write_text(str(total-remaining),encoding='ascii')
                while True:time.sleep(.1)
        svc.store.backup(progress=stop_backup)
        raise SystemExit()
    def stop_in_transaction(source,destination,notify,phase):
        if phase!='install':return copy(source,destination,notify,phase)
        def progress(status,remaining,total):
            if remaining:
                (folder/'install-started.txt').write_text(str(total-remaining),encoding='ascii')
                while True:time.sleep(.1)
        source.backup(destination,pages=1,progress=progress)
    svc.backups.copy_database=stop_in_transaction
    svc.backups.restore(user,sys.argv[2],'restore-test-password')
