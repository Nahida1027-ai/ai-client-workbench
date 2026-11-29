from pathlib import Path
path=Path(__file__).resolve().parent.parent/'app/backups.py'
source=path.read_text(encoding='utf8');start=source.index('    def restore(')
source=source[:start]+'''    def report(self,callback):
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
        required=3*source.stat().st_size+2*self.store.path.stat().st_size+256*1024*1024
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
            with tempfile.TemporaryDirectory(prefix='restore-stage-',dir=self.store.directory) as temporary:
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
                        removed=stage.sanitize(user,name,rollback)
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
            notify('complete',1,1)
            return {'restored':name,'removed_by_deletion_replay':removed,'rollback_backup':rollback,
                    'message':'恢复完成，外发暂停、平台凭据已清除，请重新登录并按需重新授权'}
'''
source=source.replace('        if path.stat().st_size>512*1024*1024:raise ValueError(\'当前恢复入口最多支持512MB备份\')\n','')
path.write_text(source,encoding='utf8')
