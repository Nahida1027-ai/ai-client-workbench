import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch
from app.service import Service
from app.store import Store
from app.backup_plan import iso,parse
from tests import test_restore_models as fixture


class BackupPlanTests(unittest.TestCase):
    setUp=fixture.RestoreModelTests.setUp
    tearDown=fixture.RestoreModelTests.tearDown
    password='restore-test-password'
    def config(self,**changes):
        plan=self.svc.backup_plan.state()[0]
        data=dict(revision=plan['revision'],enabled=True,mode='runtime',at='03:00',retention_days=30,password=self.password)
        data.update(changes)
        return self.svc.backup_plan.configure(self.owner,data)

    def test_default_disabled_then_single_due_backup_survives_service_restart(self):
        manager=self.svc.backup_plan
        self.assertIsNone(manager.run_due())
        self.config();first=manager.run_due()
        self.assertEqual(first['status'],'SUCCEEDED');self.assertGreater(first['bytes'],0)
        self.assertEqual(len(first['sha256']),64)
        self.assertIsNone(manager.run_due())
        other=Service(Store(self.tmp.name));other.backup_plan.recover()
        self.assertIsNone(other.backup_plan.run_due())
        self.assertEqual(other.backup_plan.status(self.owner)['runtime']['last_name'],first['filename'])

    def test_password_role_input_and_stale_revision_do_not_mutate_plan(self):
        plan=self.svc.backup_plan.state()[0]
        with self.assertRaises(PermissionError):self.config(password='wrong')
        for changes in ({'at':'24:00'},{'at':'3:00'},{'enabled':'true'},{'retention_days':True},{'mode':'remote'}):
            with self.assertRaises(ValueError):self.config(**changes)
        self.assertEqual(self.svc.backup_plan.state()[0],plan)
        self.config()
        with self.assertRaises(ValueError):self.config(revision=plan['revision'])
        member=self.svc.create_user({'name':'reader','password':self.password,'role':'审计只读','accounts':[self.account['id']]},self.owner)
        with self.assertRaises(PermissionError):self.svc.backup_plan.status(member)

    def test_failure_backoff_is_durable_and_does_not_expose_exception(self):
        manager=self.svc.backup_plan;stamp=dt.datetime.now(dt.timezone.utc);manager.clock=lambda:stamp
        self.config()
        with patch.object(self.store,'backup',side_effect=OSError('PRIVATE_BODY_OR_SECRET')) as backup:
            result=manager.run_due();self.assertEqual(result['code'],'WRITE_FAILED')
            self.assertIsNone(manager.run_due());self.assertEqual(backup.call_count,1)
        other=Service(Store(self.tmp.name));other.backup_plan.clock=lambda:stamp
        self.assertIsNone(other.backup_plan.run_due())
        self.assertNotIn('PRIVATE_BODY_OR_SECRET',json.dumps(other.backup_plan.status(self.owner)))
        stamp+=dt.timedelta(minutes=6)
        result=other.backup_plan.run_due();self.assertEqual(result['status'],'SUCCEEDED')
        self.assertEqual(other.backup_plan.state()[1]['failures'],0)

    def test_stale_instance_observation_cannot_create_second_backup(self):
        self.config();manager=self.svc.backup_plan;old=manager.state()
        manager.run_due();other=Service(Store(self.tmp.name)).backup_plan
        with patch.object(other,'state',return_value=old):self.assertIsNone(other.run_due())
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM backup_runs').fetchone()[0],1)

    def test_status_uses_one_snapshot_when_backup_completes_between_reads(self):
        self.config();manager=self.svc.backup_plan;other=Service(Store(self.tmp.name)).backup_plan
        original=manager.state
        def finish_after_state(db=None):
            result=original(db)
            self.assertEqual(other.run_due()['status'],'SUCCEEDED')
            return result
        with patch.object(manager,'state',side_effect=finish_after_state):
            status=manager.internal_status()
        self.assertEqual(status['runtime']['last_bytes'],0)
        self.assertEqual(status['runs'],[])
        current=manager.internal_status()
        self.assertGreater(current['runtime']['last_bytes'],0)
        self.assertEqual(current['runs'][0]['status'],'SUCCEEDED')

    def test_parallel_instances_claim_once_and_reject_plan_changes_while_running(self):
        self.config();other=Service(Store(self.tmp.name));entered=threading.Event();release=threading.Event();results=[]
        original=self.store.backup
        def delayed():entered.set();release.wait(5);return original()
        with patch.object(self.store,'backup',side_effect=delayed):
            worker=threading.Thread(target=lambda:results.append(self.svc.backup_plan.run_due()));worker.start()
            self.assertTrue(entered.wait(3))
            try:
                self.assertIsNone(other.backup_plan.run_due())
                data=dict(other.backup_plan.state()[0],password=self.password,enabled=False)
                with self.assertRaisesRegex(ValueError,'正在执行'):other.backup_plan.configure(self.owner,data)
            finally:release.set();worker.join(10)
        self.assertEqual(results[0]['status'],'SUCCEEDED')

    def test_interruption_is_not_success_and_next_start_can_retry(self):
        self.config();manager=self.svc.backup_plan
        with patch.object(self.store,'backup',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):manager.run_due()
        self.assertEqual(manager.status(self.owner)['runs'][0]['status'],'RUNNING')
        other=Service(Store(self.tmp.name)).backup_plan;other.recover()
        self.assertEqual(other.status(self.owner)['runs'][0]['status'],'INTERRUPTED')
        self.assertEqual(other.state()[1]['last_success_at'],'')
        self.assertEqual(other.run_due()['status'],'SUCCEEDED')

    def test_cleanup_failure_keeps_confirmed_success_and_reports_separate_problem(self):
        self.config();manager=self.svc.backup_plan
        with patch.object(manager,'cleanup',side_effect=OSError('synthetic cleanup denial')):
            result=manager.manual(self.owner)
        self.assertTrue((self.store.directory/'backups'/result['name']).exists())
        status=manager.status(self.owner)
        self.assertEqual(status['runs'][0]['status'],'SUCCEEDED')
        self.assertIn('CLEANUP_FAILED',[i['code'] for i in status['health']['issues']])

    def test_failed_published_copy_is_not_listed_when_quarantine_rename_is_denied(self):
        manager=self.svc.backup_plan;folder=self.store.directory/'backups';folder.mkdir(exist_ok=True)
        name='backup_20261103_030000_abcdef.sqlite3';(folder/name).write_bytes(b'corrupt synthetic database')
        with patch.object(self.store,'backup',return_value=name),patch.object(Path,'rename',side_effect=PermissionError):
            result=manager.run(trigger='manual',force=True,actor=self.owner)
        self.assertEqual(result['status'],'FAILED')
        self.assertEqual(manager.status(self.owner)['runtime']['last_success_at'],'')
        self.assertNotIn(name,[item['name'] for item in self.svc.backups.list(self.owner)])
        good=self.store.backup()
        self.assertIn(good,[item['name'] for item in self.svc.backups.list(self.owner)])
        self.config(enabled=False,retention_days=365)
        manager.clock=lambda:dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=100)
        manager.cleanup()
        self.assertTrue((folder/name).is_file())
        self.assertNotIn(name,[item['name'] for item in self.svc.backups.list(self.owner)])

    def test_restore_preserves_current_disabled_plan_and_history(self):
        manager=self.svc.backup_plan;self.config();manager.run_due();backup=self.store.backup()
        self.config(enabled=False);current=manager.state()[0]
        self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(manager.state()[0],current)
        self.assertIsNone(manager.run_due());self.assertEqual(manager.status(self.owner)['runs'][0]['status'],'SUCCEEDED')

    def test_missing_backup_and_overdue_are_visible_and_config_cannot_postpone_overdue(self):
        self.config();manager=self.svc.backup_plan;result=manager.run_due()
        stamp=parse(result['snapshot_at'])+dt.timedelta(days=2);manager.clock=lambda:stamp
        (self.store.directory/'backups'/result['filename']).unlink()
        codes=[i['code'] for i in manager.status(self.owner)['health']['issues']]
        self.assertIn('BACKUP_MISSING',codes);self.assertIn('OVERDUE',codes)
        self.config(at='23:59');self.assertLessEqual(parse(manager.state()[1]['next_due_at']),stamp)

    def test_retention_keeps_latest_three_and_current_success_even_when_old(self):
        names=[self.store.backup() for _ in range(5)];folder=self.store.directory/'backups';base=dt.datetime.now().timestamp()-100*86400
        for i,name in enumerate(names):os.utime(folder/name,(base+i,base+i))
        # Failed copies whose quarantine rename was denied cannot displace
        # the three valid copies, even if the failed files are more recent.
        for i in range(3):
            failed=f'backup_20261103_04000{i}_abcde{i}.sqlite3';(folder/failed).write_bytes(b'invalid synthetic copy')
            with self.store.connect() as db:
                db.execute('INSERT INTO backup_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (f'failed-{i}','manual','FAILED',iso(dt.datetime.now(dt.timezone.utc)),'',iso(dt.datetime.now(dt.timezone.utc)),failed,0,'','WRITE_FAILED','fixture'))
        self.svc.backup_plan.cleanup()
        self.assertEqual({r['name'] for r in self.svc.backups.list(self.owner)},set(names[-3:]))

    def test_retention_waits_for_running_backup_before_selecting_three_copies(self):
        names=[self.store.backup() for _ in range(4)];folder=self.store.directory/'backups';base=dt.datetime.now().timestamp()-100*86400
        for i,name in enumerate(names):os.utime(folder/name,(base+i,base+i))
        with self.store.connect() as db:
            db.execute('INSERT INTO backup_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                ('in-progress','manual','RUNNING',iso(dt.datetime.now(dt.timezone.utc)),'','','',0,'','','fixture'))
        self.svc.backup_plan.cleanup()
        self.assertEqual({p.name for p in folder.glob('backup_*.sqlite3')},set(names))

    def test_task_failure_is_explicit_and_orphan_task_cannot_run_runtime_plan(self):
        manager=self.svc.backup_plan
        with patch.object(manager.driver,'apply',side_effect=OSError('PRIVATE_OS_DETAIL')):
            result=self.config(mode='windows')
            self.assertEqual(result['plan']['task_state'],'UNCONFIRMED')
            self.assertIn('TASK_FAILED',[i['code'] for i in result['health']['issues']])
            self.config(mode='runtime')
        self.assertIsNone(manager.run_due(trigger='windows'))
        self.assertEqual(manager.run_due()['status'],'SUCCEEDED')

    def test_task_inspection_reports_launch_failure_and_modified_definition(self):
        manager=self.svc.backup_plan
        with patch.object(manager.driver,'apply',return_value={'state':'REGISTERED','task_name':'fixture'}):
            self.config(mode='windows')
        for code in (0,0x41301,0x41303,0x41325):
            with patch.object(manager.driver,'apply',return_value={'state':'REGISTERED','task_name':'fixture','last_result':code}):
                self.assertEqual(manager.check_task(self.owner)['plan']['task_code'],'')
        with patch.object(manager.driver,'apply',return_value={'state':'REGISTERED','task_name':'fixture','last_result':2147942402}):
            status=manager.check_task(self.owner)
            self.assertIn('TASK_EXECUTION',[i['code'] for i in status['health']['issues']])
        with patch.object(manager.driver,'apply',return_value={'state':'STALE','task_name':'fixture','last_result':0}):
            self.assertEqual(manager.check_task(self.owner)['plan']['task_code'],'TASK_MISSING')

    def test_closed_app_cli_runs_due_windows_plan_without_http_or_business_worker(self):
        manager=self.svc.backup_plan
        with patch.object(manager.driver,'apply',return_value={'state':'REGISTERED','task_name':'synthetic-only'}):self.config(mode='windows')
        launcher=Path(__file__).resolve().parent.parent/'launcher.py'
        args=[sys.executable,str(launcher),'--backup-once','--data-dir',self.tmp.name]
        result=subprocess.run(args,capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(manager.status(self.owner)['runs'][0]['status'],'SUCCEEDED')
        result=subprocess.run(args,capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(len(manager.status(self.owner)['runs']),1)
