"""Validated backup restore with deletion replay and no restored sending credentials."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from .security import protect,unprotect
from .store import Store,now,SCHEMA_VERSION


class BackupManager:
    def __init__(self,core):self.core=core;self.store=core.store

    def iter_ledger(self):
        path=self.store.directory/'privacy-ledger.jsonl'
        if path.is_symlink():raise ValueError('删除日志路径异常，已停止恢复或清理')
        if not path.exists():return
        try:
            with path.open('r',encoding='ascii') as file:
                for line in file:
                    if line.strip():
                        record=json.loads(unprotect(line.strip()))
                        if not isinstance(record,dict) or not isinstance(record.get('ids'),list) or any(not isinstance(rid,str) for rid in record['ids']):raise ValueError('invalid deletion ledger')
                        yield record
        except Exception:raise ValueError('删除日志损坏或无法解密，已停止恢复，避免重新出现已删除的数据') from None
    def ledger(self):return list(self.iter_ledger())

    def remember_deletion(self,ids):
        # Written durably before deleting database records; the intent survives a later restore.
        record={'time':now(),'ids':list(dict.fromkeys(ids))}
        with self.store.lock:
            for _ in self.iter_ledger():pass # Never append after a corrupt/incomplete log.
            path=self.store.directory/'privacy-ledger.jsonl'
            with path.open('a',encoding='ascii') as file:
                file.write(protect(json.dumps(record))+'\n');file.flush();os.fsync(file.fileno())

    def list(self,user):
        self.core.owner(user)
        folder=self.store.directory/'backups'
        if not folder.exists():return []
        if folder.is_symlink() or folder.resolve().parent!=self.store.directory.resolve():
            raise ValueError('备份目录路径无效')
        with self.store.connect() as db:
            rejected={row[0] for row in db.execute("SELECT filename FROM backup_runs WHERE status IN ('FAILED','INTERRUPTED') AND filename!=''")}
        return [{'name':p.name,'bytes':p.stat().st_size,'modified_at':p.stat().st_mtime}
                for p in sorted(folder.glob('backup_*.sqlite3'),reverse=True) if not p.is_symlink() and p.name not in rejected]

    def _resolve(self,name):
        if not isinstance(name,str) or not re.fullmatch(r'backup_\d{8}_\d{6}_[0-9a-f]{6}\.sqlite3',name):
            raise ValueError('只能恢复本机备份列表中的文件')
        directory=self.store.directory/'backups';folder=directory.resolve();path=folder/name
        if directory.is_symlink() or folder.parent!=self.store.directory.resolve():raise ValueError('备份目录路径无效')
        if path.is_symlink() or path.resolve().parent!=folder or not path.is_file():raise ValueError('备份文件不存在或路径无效')
        return path

    def report(self,callback):
        import time
        last={'phase':'','at':0}
        def notify(phase,done=0,total=0):
            stamp=time.monotonic()
            if callback and (phase!=last['phase'] or done==total and total>0 or stamp-last['at']>.25):
                callback({'phase':phase,'done':done,'total':total})
                last.update(phase=phase,at=stamp)
        return notify

    def space(self,source):
        import shutil
        with self.store.connect() as db:current_bytes=db.execute('PRAGMA page_count').fetchone()[0]*db.execute('PRAGMA page_size').fetchone()[0]
        required=3*source.stat().st_size+2*current_bytes+256*1024*1024
        if shutil.disk_usage(self.store.directory).free<required:raise ValueError('可用磁盘空间不足以保存回滚备份、校验副本和事务日志，请先释放空间')
        return required

    def copy_database(self,source,destination,notify,phase):
        import time
        busy_since=time.monotonic()
        def progress(status,remaining,total):
            nonlocal busy_since
            if status in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                if time.monotonic()-busy_since>20:raise ValueError('数据库被其他程序占用，请关闭占用后重新恢复')
            else:busy_since=time.monotonic()
            # A DONE callback runs after SQLite has committed. Do not let an observer
            # exception turn a committed cutover into an apparent rollback.
            if phase!='install' or remaining:notify(phase,total-remaining,total)
        source.backup(destination,pages=256,progress=progress,sleep=.05)

    def restore(self,user,name,password,progress=None):
        from copy import copy
        from .restore_stage import RestoreStage
        self.core.owner(user);self.core.access.reauthenticate(user,password)
        source_path=self._resolve(name);self.space(source_path);notify=self.report(progress)
        notify('waiting')
        with self.core.gate.exclusive(),self.store.lock:
            # Recheck after draining active work, before writing any recovery files.
            source_path=self._resolve(name);self.space(source_path)
            notify('rollback')
            rollback=self.store.backup(progress=lambda status,remaining,total:notify('rollback',total-remaining,total))
            rollback_path=self._resolve(rollback)
            with tempfile.TemporaryDirectory(prefix='restore-stage-',dir=self.store.directory,ignore_cleanup_errors=True) as temporary:
                target=Path(temporary)/'workbench.sqlite3'
                try:
                    notify('integrity')
                    with closing(sqlite3.connect(source_path.as_uri()+'?mode=ro',uri=True)) as source:
                        source.execute('PRAGMA trusted_schema=OFF')
                        if source.execute("SELECT 1 FROM sqlite_master WHERE type IN ('view','trigger')").fetchone():raise ValueError('不支持包含额外视图或触发器的备份')
                        if source.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('备份完整性检查失败')
                        if source.execute('PRAGMA user_version').fetchone()[0]>SCHEMA_VERSION:raise ValueError('备份由更新版本创建')
                        with closing(sqlite3.connect(target)) as destination:self.copy_database(source,destination,notify,'stage_copy')
                    staged=Store(temporary)
                    with staged.connect() as db:
                        db.execute('ATTACH DATABASE ? AS present',(str(rollback_path),))
                        stage=RestoreStage(self.core,staged,db,notify)
                        stage.validate(self.iter_ledger())
                        removed,safety=stage.sanitize(user,name,rollback)
                    # Prepare all in-memory state before the final transaction. Avoid a
                    # post-commit schema write that could fail after the database changed.
                    prepared=copy(staged.query);prepared.store=self.store
                    notify('install')
                    with closing(sqlite3.connect(target)) as source,self.store.connect() as destination:
                        self.copy_database(source,destination,notify,'install')
                except (ValueError,sqlite3.DatabaseError):raise
                except Exception:raise ValueError('恢复验证或复制失败，当前数据库未替换；请检查磁盘和备份所属Windows用户') from None
                self.store.query=prepared;self.core.systems.rotate()
                with self.core.imports.cache_lock:self.core.imports.cache.clear()
            # Reporting/temporary cleanup cannot turn an already committed restore
            # into a false failure that encourages a second restore.
            try:notify('complete',1,1)
            except Exception:pass
            return {'restored':name,'removed_by_deletion_replay':removed,'rollback_backup':rollback,
                    'preserved_current_safety':safety,
                    'temporary_cleanup_pending':Path(temporary).exists(),
                    'message':'恢复完成，外发暂停、平台凭据已清除，请重新登录并按需重新授权'}
