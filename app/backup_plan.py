"""Durable local backup scheduling, health and current-user task integration."""
from contextlib import closing
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import threading
from .store import uid
from .windows_backup import WindowsBackupTask

ERRORS = {'LOW_DISK': '备份空间不足，请释放空间后重试',
          'LEDGER_INVALID': '删除日志无法核验，已停止备份，请检查数据目录',
          'INTEGRITY': '备份完整性校验失败，未计为成功',
          'WRITE_FAILED': '备份未完成，请检查磁盘、数据目录权限及程序运行状态',
          'INTERRUPTED': '上次备份被中断，尚未获得成功确认',
          'TASK_FAILED': 'Windows 任务设置或核对失败，程序关闭后不能保证执行',
          'TASK_MISSING': 'Windows 任务缺失或定义已改变，请重新保存备份计划',
          'TASK_EXECUTION': 'Windows 任务最近一次执行未成功，请核对程序路径、系统任务历史并立即备份',
          'CLEANUP_FAILED': '备份已完成，但旧备份清理未完成，请检查目录权限'}


def iso(stamp):
    return stamp.astimezone(dt.timezone.utc).isoformat(timespec='seconds')


def parse(value):
    return dt.datetime.fromisoformat(value) if value else None


def next_daily(stamp, at):
    hour, minute = map(int, at.split(':'))
    local = stamp.astimezone()
    candidate = dt.datetime.combine(local.date(), dt.time(hour, minute)).astimezone(dt.timezone.utc)
    if candidate <= stamp:
        candidate = dt.datetime.combine(local.date() + dt.timedelta(days=1), dt.time(hour, minute)).astimezone(dt.timezone.utc)
    return iso(candidate)


class BackupFailure(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(ERRORS[code])


class BackupPlan:
    def __init__(self, core):
        self.core = core
        self.store = core.store
        self.clock = lambda: dt.datetime.now(dt.timezone.utc)
        self.control = threading.Lock()
        self.internal_error = False
        self.driver = WindowsBackupTask(self.store.directory)
        self.store.set_default('backup_plan', {'revision': uid(), 'enabled': False, 'mode': 'runtime',
            'at': '03:00', 'retention_days': 30, 'task_state': 'NOT_CONFIGURED', 'task_name': '',
            'task_code': '', 'task_checked_at': '', 'configured_by': '', 'updated_at': ''})
        self.store.set_default('backup_runtime', {'next_due_at': '', 'retry_at': '', 'last_success_at': '',
            'last_name': '', 'last_bytes': 0, 'last_attempt_at': '', 'failures': 0, 'last_error': ''})

    def current_owner(self, user):
        current = self.core.current_user(user['id'])
        self.core.owner(current)
        return current

    def state(self, db=None):
        if db is None:
            with self.store.connect() as connection:
                return self.state(connection)
        values={row['key']:json.loads(row['value']) for row in db.execute("SELECT key,value FROM settings WHERE key IN ('backup_plan','backup_runtime')")}
        return values['backup_plan'], values['backup_runtime']

    def status(self, user):
        self.current_owner(user)
        return self.internal_status()

    def internal_status(self):
        with self.store.connect() as db:
            db.execute('BEGIN')
            plan, state = self.state(db)
            runs = [dict(row) for row in db.execute('SELECT * FROM backup_runs ORDER BY started_at DESC,id DESC LIMIT 20')]
            running = bool(db.execute("SELECT 1 FROM backup_runs WHERE status='RUNNING' LIMIT 1").fetchone())
        stamp = self.clock()
        issues = []
        last = parse(state['last_success_at'])
        age = max(0, (stamp - last).total_seconds()) if last else None
        if any(parse(state.get(key)) and parse(state[key]) > stamp + dt.timedelta(seconds=60) for key in ('last_success_at','last_attempt_at')):
            issues.append({'code': 'CLOCK_SKEW', 'message': '系统时间早于已记录备份时间，请先核对系统时钟'})
        if state['last_error']:
            issues.append({'code': state['last_error'], 'message': ERRORS.get(state['last_error'], ERRORS['WRITE_FAILED'])})
        if plan.get('task_code'):
            issues.append({'code': plan['task_code'], 'message': ERRORS.get(plan['task_code'], ERRORS['TASK_FAILED'])})
        if state.get('cleanup_error'):
            issues.append({'code':'CLEANUP_FAILED','message':ERRORS['CLEANUP_FAILED']})
        if self.internal_error:
            issues.append({'code':'WRITE_FAILED','message':ERRORS['WRITE_FAILED']})
        if last:
            try:
                path = self.core.backups._resolve(state['last_name'])
                available = path.stat().st_size == state['last_bytes']
            except (ValueError,OSError):
                available = False
            if not available:
                issues.append({'code': 'BACKUP_MISSING', 'message': '最近一次成功备份文件缺失或大小已改变，请重新备份'})
            if plan['enabled'] and age >= 86400:
                issues.append({'code': 'OVERDUE', 'message': '最近备份已超过24小时，请检查计划并立即备份'})
        elif plan['enabled'] and state['next_due_at'] and stamp > parse(state['next_due_at']) + dt.timedelta(minutes=5):
            issues.append({'code': 'OVERDUE', 'message': '首次备份尚未完成，请检查程序运行和磁盘状态'})
        for run in runs:
            run['message'] = ERRORS.get(run['code'], '')
        return {'plan': plan, 'runtime': state, 'runs': runs,
                'health': {'issues': issues, 'last_backup_age_seconds': age,
                           'running': running,
                           'rpo_hours_target': 24, 'same_machine_only': True},
                'local_time_zone': self.clock().astimezone().tzname()}

    def configure(self, user, data):
        user = self.current_owner(user)
        self.core.access.reauthenticate(user, data.get('password', ''))
        if type(data.get('enabled')) is not bool or data.get('mode') not in ('runtime', 'windows'):
            raise ValueError('请选择有效的备份开关与执行方式')
        at = data.get('at')
        if not isinstance(at, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', at):
            raise ValueError('每日时间需为00:00至23:59')
        days = data.get('retention_days', 30)
        if type(days) is not int or not 7 <= days <= 365:
            raise ValueError('备份保留天数需为7至365的整数')
        if not self.control.acquire(blocking=False):
            raise ValueError('已有备份或计划操作正在执行，请稍后重试')
        try:
            plan, state = self.state()
            if data.get('revision') != plan['revision']:
                raise ValueError('备份计划已改变，请刷新后重试')
            needs_task = plan['mode'] == 'windows' or plan.get('task_state') in ('REGISTERED','UNCONFIRMED','STALE','MISSING')
            stamp = self.clock()
            plan.update(enabled=data['enabled'], mode=data['mode'], at=at, retention_days=days,
                revision=uid(), configured_by=user['id'], updated_at=iso(stamp), task_code='')
            # Persist desired state before touching Windows. A stale/orphan task always
            # reads this state and cannot silently re-enable a disabled plan.
            with self.store.lock, self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current=json.loads(db.execute("SELECT value FROM settings WHERE key='backup_plan'").fetchone()[0])
                if current['revision']!=data['revision']:
                    raise ValueError('备份计划已改变，请刷新后重试')
                if db.execute("SELECT 1 FROM backup_runs WHERE status='RUNNING'").fetchone():
                    raise ValueError('备份正在执行，请完成后修改计划')
                state=json.loads(db.execute("SELECT value FROM settings WHERE key='backup_runtime'").fetchone()[0])
                recent=state['last_success_at'] and dt.timedelta(0)<=stamp-parse(state['last_success_at'])<dt.timedelta(days=1)
                state['next_due_at']=(next_daily(stamp,at) if current['enabled'] and recent and not self.due(current,state,stamp) else iso(stamp)) if plan['enabled'] else ''
                state['retry_at']=''
                self.save(db, 'backup_plan', plan)
                self.save(db, 'backup_runtime', state)
                self.store.log(user, 'backup.plan_configured', detail=f"enabled={plan['enabled']}; mode={plan['mode']}; at={at}", db=db)
            operation = 'install' if plan['enabled'] and plan['mode'] == 'windows' else ('remove' if needs_task else None)
            if operation:
                try:
                    result = self.driver.apply(operation, at)
                    plan.update(task_state=result['state'], task_name=result['task_name'], task_checked_at=iso(self.clock()))
                    if operation == 'install' and result['state'] != 'REGISTERED':
                        plan['task_code'] = 'TASK_MISSING'
                except Exception:
                    plan.update(task_state='UNCONFIRMED', task_code='TASK_FAILED', task_checked_at=iso(self.clock()))
            else:
                plan.update(task_state='NOT_CONFIGURED', task_name='')
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current=json.loads(db.execute("SELECT value FROM settings WHERE key='backup_plan'").fetchone()[0])
                if current['revision']!=plan['revision']:
                    raise ValueError('备份计划已再次改变，请重新核对Windows任务')
                self.save(db,'backup_plan',plan)
            return self.internal_status()
        finally:
            self.control.release()

    @staticmethod
    def save(db, key, value):
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, json.dumps(value, ensure_ascii=False)))

    def check_task(self, user=None):
        if user is not None:
            self.current_owner(user)
        if not self.control.acquire(blocking=False):
            raise ValueError('备份正在执行，请稍后核对')
        try:
            plan, _ = self.state()
            if plan['mode'] == 'windows' or plan.get('task_name'):
                try:
                    result = self.driver.apply('inspect', plan['at'])
                    plan.update(task_state=result['state'], task_name=result['task_name'], task_code='')
                    plan['task_status']=result.get('task_status','Unknown')
                    if plan['enabled'] and plan['mode'] == 'windows' and result['state'] != 'REGISTERED':
                        plan['task_code'] = 'TASK_MISSING'
                    elif (not plan['enabled'] or plan['mode']!='windows') and result['state'] in ('REGISTERED','STALE'):
                        plan['task_code']='TASK_FAILED'
                    plan['task_last_result']=result.get('last_result')
                    if (plan['enabled'] and plan['mode']=='windows' and result['state']=='REGISTERED'
                            and result.get('last_result') not in (None,0,0x41300,0x41301,0x41303,0x41325)):
                        plan['task_code']='TASK_EXECUTION'
                except Exception:
                    plan.update(task_state='UNCONFIRMED', task_code='TASK_FAILED')
                plan['task_checked_at'] = iso(self.clock())
                self.store.setting('backup_plan', plan)
            return self.internal_status()
        finally:
            self.control.release()

    def recover(self):
        with self.store.lock, self.store.connect() as db:
            rows = db.execute("SELECT id FROM backup_runs WHERE status='RUNNING'").fetchall()
            if rows:
                db.execute("UPDATE backup_runs SET status='INTERRUPTED',finished_at=?,code='INTERRUPTED' WHERE status='RUNNING'", (iso(self.clock()),))
                state = self.store.setting('backup_runtime')
                state.update(last_error='INTERRUPTED', retry_at='', next_due_at=iso(self.clock()))
                self.save(db, 'backup_runtime', state)

    def due(self, plan, state, stamp):
        if not plan['enabled']:
            return False
        if any(parse(state.get(key)) and parse(state[key]) > stamp + dt.timedelta(seconds=60)
               for key in ('last_success_at', 'last_attempt_at')):
            return False
        return (not state['next_due_at'] or parse(state['next_due_at']) <= stamp) and (not state['retry_at'] or parse(state['retry_at']) <= stamp)

    def run_due(self, trigger='scheduled'):
        return self.run(trigger=trigger, force=False)

    def manual(self, user):
        user = self.current_owner(user)
        result = self.run(trigger='manual', force=True, actor=user)
        if not result or result['status'] != 'SUCCEEDED':
            raise ValueError(ERRORS.get((result or {}).get('code'), '已有备份任务正在执行，请稍后重试'))
        return {'name': result['filename'], 'directory': str(self.store.directory / 'backups'), 'run_id': result['id']}

    def run(self, trigger='scheduled', force=False, actor=None):
        if trigger not in ('scheduled', 'windows', 'manual'):
            raise ValueError('无效的备份触发方式')
        if not self.control.acquire(blocking=False):
            return None
        try:
            plan, state = self.state()
            stamp = self.clock()
            if trigger=='windows' and plan['mode']!='windows':
                return None
            if not force and not self.due(plan, state, stamp):
                return None
            run_id = uid()
            with self.store.lock, self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                plan=json.loads(db.execute("SELECT value FROM settings WHERE key='backup_plan'").fetchone()[0])
                state=json.loads(db.execute("SELECT value FROM settings WHERE key='backup_runtime'").fetchone()[0])
                if trigger=='windows' and plan['mode']!='windows':
                    return None
                if not force and not self.due(plan,state,stamp):
                    return None
                if db.execute("SELECT 1 FROM backup_runs WHERE status='RUNNING'").fetchone():
                    return None
                db.execute('INSERT INTO backup_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (run_id, trigger, 'RUNNING', iso(stamp), '', '', '', 0, '', '', plan['revision']))
                state['last_attempt_at'] = iso(stamp)
                self.save(db, 'backup_runtime', state)
            name = ''
            code = ''
            snapshot = self.clock()
            try:
                with self.store.lock:
                    try:
                        for _ in self.core.backups.iter_ledger():
                            pass
                    except ValueError:
                        raise BackupFailure('LEDGER_INVALID') from None
                    with self.store.connect() as db:
                        size = db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0]
                    if shutil.disk_usage(self.store.directory).free < size * 2 + 64 * 1024 * 1024:
                        raise BackupFailure('LOW_DISK')
                    snapshot = self.clock()
                    name = self.store.backup()
                    path = self.core.backups._resolve(name)
                    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as backup:
                        if backup.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                            raise BackupFailure('INTEGRITY')
                    digest = hashlib.sha256()
                    with path.open('rb') as file:
                        while chunk := file.read(1024 * 1024):
                            digest.update(chunk)
                    byte_count = path.stat().st_size
            except Exception as exc:
                code = exc.code if isinstance(exc, BackupFailure) else 'WRITE_FAILED'
                if name:
                    try:
                        path=self.core.backups._resolve(name)
                        quarantine=path.with_name('.unverified_'+path.name)
                        if quarantine.resolve().parent==path.resolve().parent and not quarantine.exists():
                            path.rename(quarantine)
                    except (OSError,ValueError):
                        pass
            finished = iso(self.clock())
            with self.store.lock, self.store.connect() as db:
                status = 'FAILED' if code else 'SUCCEEDED'
                db.execute('UPDATE backup_runs SET status=?,snapshot_at=?,finished_at=?,filename=?,bytes=?,sha256=?,code=? WHERE id=?',
                    (status, iso(snapshot), finished, name, byte_count if not code else 0, digest.hexdigest() if not code else '', code, run_id))
                if code:
                    state['failures'] += 1
                    state.update(last_error=code, retry_at=iso(self.clock() + dt.timedelta(seconds=min(3600, 300 * 2 ** min(state['failures'] - 1, 4)))))
                else:
                    state.update(last_success_at=iso(snapshot), last_name=name, last_bytes=byte_count, failures=0, last_error='', retry_at='', next_due_at=next_daily(self.clock(), plan['at']) if plan['enabled'] else '')
                self.save(db, 'backup_runtime', state)
                self.store.log(actor or 'backup.maintenance', 'backup.failed' if code else 'backup.created', name or run_id, code or trigger, db=db)
                result = dict(db.execute('SELECT * FROM backup_runs WHERE id=?', (run_id,)).fetchone())
            if not code:
                try:
                    self.cleanup()
                    self.internal_error=False
                except Exception:
                    try:
                        current=self.store.setting('backup_runtime');current['cleanup_error']=True
                        self.store.setting('backup_runtime',current)
                    except Exception:
                        self.internal_error=True
            return result
        finally:
            self.control.release()

    def cleanup(self):
        with self.store.lock:
            with self.store.connect() as db:
                if db.execute("SELECT 1 FROM backup_runs WHERE status='RUNNING' LIMIT 1").fetchone():
                    return
                rejected={row[0] for row in db.execute("SELECT filename FROM backup_runs WHERE status IN ('FAILED','INTERRUPTED') AND filename!=''")}
            self.cleanup_owned(rejected)

    def cleanup_owned(self, rejected):
        plan, state = self.state()
        folder = self.store.directory / 'backups'
        if folder.exists():
            if folder.is_symlink() or folder.resolve().parent != self.store.directory.resolve():
                raise ValueError('备份目录路径无效')
            files = sorted((p for p in folder.glob('backup_*.sqlite3') if not p.is_symlink() and p.resolve().parent == folder.resolve()), key=lambda p: p.stat().st_mtime, reverse=True)
            eligible=[p for p in files if p.name not in rejected]
            keep = {p.name for p in eligible[:3]} | {state['last_name']}
            cutoff = self.clock().timestamp() - plan['retention_days'] * 86400
            for file in files:
                if file.name not in keep and file.stat().st_mtime < cutoff:
                    file.unlink()
        with self.store.connect() as db:
            history_cutoff=iso(self.clock() - dt.timedelta(days=90))
            db.execute("DELETE FROM backup_runs WHERE status NOT IN ('RUNNING','FAILED') AND finished_at<?", (history_cutoff,))
            # Preserve the rejection marker while an unverified published copy
            # still exists, including when Windows denied its quarantine rename.
            for row in db.execute("SELECT id,filename FROM backup_runs WHERE status='FAILED' AND finished_at<?",(history_cutoff,)).fetchall():
                try:
                    self.core.backups._resolve(row['filename'])
                except ValueError:
                    db.execute('DELETE FROM backup_runs WHERE id=?',(row['id'],))
            state=json.loads(db.execute("SELECT value FROM settings WHERE key='backup_runtime'").fetchone()[0])
            if state.get('cleanup_error'):
                state['cleanup_error']=False;self.save(db,'backup_runtime',state)

    def restore_current(self, db):
        for key in ('backup_plan', 'backup_runtime'):
            db.execute('DELETE FROM settings WHERE key=?', (key,))
            db.execute('INSERT INTO settings SELECT * FROM present.settings WHERE key=?', (key,))
        db.execute('DELETE FROM backup_runs')
        db.execute('INSERT INTO backup_runs SELECT * FROM present.backup_runs')
        row = db.execute("SELECT value FROM settings WHERE key='backup_runtime'").fetchone()
        if row:
            state = json.loads(row[0])
            state.update(next_due_at=iso(self.clock()), retry_at='')
            self.save(db, 'backup_runtime', state)


def run_backup_scheduler(service, stop):
    while not stop.is_set():
        try:
            with service.gate.operation():
                plan, _ = service.backup_plan.state()
                if plan['enabled'] and plan['mode'] == 'windows' and (not plan['task_checked_at'] or parse(plan['task_checked_at']) < service.backup_plan.clock() - dt.timedelta(minutes=5)):
                    service.backup_plan.check_task()
                service.backup_plan.run_due()
        except Exception:
            if not service.gate.maintenance:
                service.backup_plan.internal_error=True
        stop.wait(30)
