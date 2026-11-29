import datetime as dt
import http.client
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from app.server import LocalServer
from app.store import Store
from app.service import Service
from tests import test_restore_models as fixture,test_privacy as client


class RecoveryCoreTests(unittest.TestCase):
    setUp=fixture.RestoreModelTests.setUp
    tearDown=fixture.RestoreModelTests.tearDown
    customer=fixture.RestoreModelTests.customer
    password='restore-test-password'
    def test_disk_preflight_rejects_before_creating_rollback_or_changing_data(self):
        backup=self.store.backup();kept=self.customer('当前资料')
        before={p.name for p in (self.store.directory/'backups').iterdir()}
        with patch('shutil.disk_usage',return_value=type('Usage',(),{'free':0})()):
            with self.assertRaisesRegex(ValueError,'空间不足'):self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.store.get(kept['id'])['name'],'当前资料');self.assertEqual({p.name for p in (self.store.directory/'backups').iterdir()},before)
    def test_staging_failure_leaves_live_records_permissions_and_audit_unchanged(self):
        backup=self.store.backup();kept=self.customer('当前资料');phases=[]
        def observer(value):
            phases.append(value['phase'])
            if value['phase']=='sanitize':raise OSError('synthetic staging failure')
        with self.assertRaises(ValueError):self.svc.backups.restore(self.owner,backup,self.password,progress=observer)
        self.assertEqual(self.store.get(kept['id'])['name'],'当前资料');self.assertFalse(self.svc.gate.maintenance)
        with self.store.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='backup.restored'").fetchone()[0],0)
        self.assertIn('sanitize',phases);self.assertFalse(list(self.store.directory.glob('restore-stage-*')))
    def test_mid_transaction_install_failure_rolls_back_live_sqlite_and_keeps_current_record(self):
        with self.store.connect() as db:
            for i in range(45):self.store.put('source',{'content_text':'合成恢复事务测试'*1800,'external_id':str(i)},self.account['id'],db=db)
        backup=self.store.backup();kept=self.customer('备份之后必须保留');copy=self.svc.backups.copy_database;copied=[]
        def fail(source,destination,notify,phase):
            if phase!='install':return copy(source,destination,notify,phase)
            def interrupt(status,remaining,total):
                if remaining>0:copied.append(total-remaining);raise sqlite3.OperationalError('synthetic IO failure')
            source.backup(destination,pages=1,progress=interrupt)
        with patch.object(self.svc.backups,'copy_database',side_effect=fail),self.assertRaises(sqlite3.DatabaseError):self.svc.backups.restore(self.owner,backup,self.password)
        self.assertTrue(copied);self.assertGreater(copied[0],0);self.assertEqual(self.store.get(kept['id'])['name'],'备份之后必须保留')
        with self.store.connect() as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok');self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='backup.restored'").fetchone()[0],0)
    def test_deletion_closure_handles_cycles_cross_account_links_and_current_only_ledger_ids(self):
        source=self.store.put('source',{'content_text':'合成原文'},self.account['id'])
        lead=self.store.put('lead',{'name':'机会','source_id':source['id'],'status':'已确认'},self.account['id'])
        customer=self.store.put('customer',{'name':'客户','source_lead_id':lead['id']},self.account['id'])
        self.store.put('lead',dict(lead,customer_id=customer['id']),self.account['id'],lead['id'],lead['version'])
        task=self.store.put('task',{'title':'跟进','customer_id':customer['id']},self.account['id'])
        b=self.svc.save(self.owner,'account',{'name':'另一个账号','platform':'B站','business_line':'软件'})
        other=self.store.put('customer',{'name':'独立保留'},b['id'])
        link=self.svc.customer_links.link(self.owner,customer['id'],other['id'],'合成双侧身份核对证据')
        backup=self.store.backup();self.svc.backups.remember_deletion([source['id'],'not-in-backup'])
        result=self.svc.backups.restore(self.owner,backup,self.password)
        for r in (source,lead,customer,task,link):
            with self.assertRaises(ValueError):self.store.get(r['id'])
        self.assertEqual(result['removed_by_deletion_replay'],5);self.assertEqual(self.store.get(other['id'])['name'],'独立保留')
    def test_completed_backup_contains_no_restore_graph_tables_and_has_committed_audit(self):
        self.customer('保留');backup=self.store.backup();events=[]
        self.svc.backups.restore(self.owner,backup,self.password,progress=events.append)
        self.assertEqual(events[-1]['phase'],'complete')
        with self.store.connect() as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'restore_%'").fetchall())
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='backup.restored'").fetchone()[0],1)
    def test_completion_observer_failure_cannot_claim_the_committed_restore_failed(self):
        backup=self.store.backup();discard=self.customer('备份后资料')
        def observer(value):
            if value['phase']=='complete':raise OSError('synthetic disconnected completion observer')
        result=self.svc.backups.restore(self.owner,backup,self.password,progress=observer)
        self.assertEqual(result['restored'],backup)
        with self.assertRaises(ValueError):self.store.get(discard['id'])
    def test_failed_backup_does_not_publish_partial_file(self):
        before=set((self.store.directory/'backups').glob('*')) if (self.store.directory/'backups').exists() else set()
        def fail(status,remaining,total):raise OSError('synthetic backup write failure')
        with self.assertRaises(OSError):self.store.backup(progress=fail)
        self.assertEqual(set((self.store.directory/'backups').glob('backup_*.sqlite3')),before)
    def test_restore_keeps_new_and_updated_refusals_and_revoked_identity_links(self):
        conv=self.svc.save(self.owner,'conversation',{'account_id':self.account['id'],'name':'合成咨询','identity':'restore-recipient','question':'软件咨询','basis':'合成验证记录'})
        draft=self.svc.create_draft(self.owner,conv)
        left=self.customer('左侧客户');right=self.customer('右侧客户')
        link=self.svc.customer_links.link(self.owner,left['id'],right['id'],'合成材料中人工核实身份关联')
        old=self.svc.save(self.owner,'suppression',{'account_id':self.account['id'],'identity':'existing-recipient','scope':'此账号所有用途','reason':'旧拒绝原因'})
        backup=self.store.backup()
        self.svc.save(self.owner,'suppression',dict(old,reason='恢复前最新拒绝原因'),old['id'],old['version'])
        refusal=self.svc.save(self.owner,'suppression',{'account_id':self.account['id'],'identity':conv['identity'],'scope':'此账号所有用途','reason':'备份之后用户明确拒绝'})
        self.svc.customer_links.unlink(self.owner,link['id'],'备份之后核对错误并撤销关联')
        result=self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.store.get(refusal['id'])['reason'],'备份之后用户明确拒绝')
        self.assertEqual(self.store.get(old['id'])['reason'],'恢复前最新拒绝原因')
        self.assertEqual(self.store.get(link['id'])['status'],'已撤销')
        self.assertEqual([r['id'] for r in self.svc.customer_links.related(self.owner,left['id'])],[left['id']])
        self.assertIn('接收方已禁止联系',self.svc.delivery.reasons(self.owner,self.store.get(draft['id'])))
        self.assertEqual(result['preserved_current_safety'],{'copied':3,'inserted':1,'identity_revocations':1})
    def test_current_safety_does_not_revive_deleted_ids_or_absent_accounts(self):
        backup=self.store.backup()
        refusal=self.svc.save(self.owner,'suppression',{'account_id':self.account['id'],'identity':'deleted-recipient','scope':'此账号所有用途','reason':'删除测试'})
        # The deletion intent is authoritative even if an interrupted purge left a row.
        self.svc.backups.remember_deletion([refusal['id']])
        account=self.svc.save(self.owner,'account',{'name':'备份之后的账号','platform':'B站','business_line':'软件'})
        orphan=self.svc.save(self.owner,'suppression',{'account_id':account['id'],'identity':'new-account-recipient','scope':'此账号所有用途','reason':'未恢复账号的拒绝记录'})
        result=self.svc.backups.restore(self.owner,backup,self.password)
        for rid in (refusal['id'],orphan['id'],account['id']):
            with self.assertRaises(ValueError):self.store.get(rid)
        self.assertEqual(result['preserved_current_safety']['copied'],0)
    def test_backup_name_collision_never_overwrites_a_completed_backup(self):
        fixed=dt.datetime(2026,11,2,12,0,0)
        with patch('app.store.uid',return_value='a'*32),patch('app.store.dt.datetime') as clock:
            clock.now.return_value=fixed
            name=self.store.backup();path=self.store.directory/'backups'/name;original=path.read_bytes()
            with self.assertRaises(FileExistsError):self.store.backup()
        self.assertEqual(path.read_bytes(),original);self.assertFalse(list(path.parent.glob('.pending_*')))
    def test_space_estimate_includes_logical_pages_still_in_wal(self):
        name=self.store.backup();source=self.store.directory/'backups'/name
        with self.store.connect() as reader:
            reader.execute('BEGIN');reader.execute('SELECT count(*) FROM records').fetchone()
            with self.store.connect() as writer:
                writer.execute('PRAGMA wal_autocheckpoint=0')
                writer.execute('INSERT INTO settings VALUES (?,?)',('synthetic-wal-space',json.dumps('x'*(2*1024*1024))))
            with self.store.connect() as db:logical=db.execute('PRAGMA page_count').fetchone()[0]*db.execute('PRAGMA page_size').fetchone()[0]
            self.assertGreater(logical,self.store.path.stat().st_size)
            required=3*source.stat().st_size+2*logical+256*1024*1024
            with patch('shutil.disk_usage',return_value=type('Usage',(),{'free':required-1})()):
                with self.assertRaisesRegex(ValueError,'空间不足'):self.svc.backups.space(source)
            with patch('shutil.disk_usage',return_value=type('Usage',(),{'free':required})()):self.assertEqual(self.svc.backups.space(source),required)
    def test_forced_stop_during_backup_never_lists_a_partial_copy(self):
        with tempfile.TemporaryDirectory(prefix='recovery-crash-') as directory:
            folder=Path(directory).resolve();self.assertEqual(folder.parent,Path(tempfile.gettempdir()).resolve())
            svc=Service(Store(folder));owner=svc.create_user({'name':'owner','password':self.password})
            account=svc.save(owner,'account',{'name':'合成备份中断测试','platform':'B站','business_line':'软件'})
            with svc.store.connect() as db:
                for i in range(40):svc.store.put('source',{'content_text':'合成备份强制停止材料'*1800,'external_id':str(i)},account['id'],db=db)
            process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('recovery_crash_worker.py')),str(folder),'--backup'],creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                marker=folder/'backup-started.txt';deadline=time.monotonic()+20
                while not marker.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.05)
                self.assertTrue(marker.exists());self.assertGreater(int(marker.read_text()),0)
                process.kill();process.wait(10)
            finally:
                if process.poll() is None:process.kill();process.wait(10)
            self.assertEqual(svc.backups.list(owner),[])
            self.assertTrue(list((folder/'backups').glob('.pending_backup_*')))
            with svc.store.connect() as db:self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
    def test_forced_process_stop_during_install_reopens_original_database(self):
        with tempfile.TemporaryDirectory(prefix='recovery-crash-') as directory:
            folder=Path(directory).resolve();self.assertEqual(folder.parent,Path(tempfile.gettempdir()).resolve())
            svc=Service(Store(folder));owner=svc.create_user({'name':'owner','password':self.password})
            account=svc.save(owner,'account',{'name':'合成强制停止测试','platform':'B站','business_line':'软件'})
            with svc.store.connect() as db:
                for i in range(40):svc.store.put('source',{'content_text':'合成记录强制停止测试'*1800,'external_id':str(i)},account['id'],db=db)
            backup=svc.store.backup();kept=svc.store.put('customer',{'name':'强制停止后仍须保留'},account['id'])
            worker=Path(__file__).with_name('recovery_crash_worker.py')
            process=subprocess.Popen([sys.executable,str(worker),str(folder),backup],creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                marker=folder/'install-started.txt';deadline=time.monotonic()+20
                while not marker.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.05)
                self.assertTrue(marker.exists(),'Isolated worker did not reach the install transaction');self.assertGreater(int(marker.read_text()),0)
                process.kill();process.wait(10)
            finally:
                if process.poll() is None:process.kill();process.wait(10)
            reopened=Store(folder);self.assertEqual(reopened.get(kept['id'])['name'],'强制停止后仍须保留')
            with reopened.connect() as db:self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')


class RecoveryHTTPTests(unittest.TestCase):
    customer=fixture.RestoreModelTests.customer
    call=client.PrivacyTests.call
    login=client.PrivacyTests.login
    password='restore-test-password'
    def setUp(self):
        fixture.RestoreModelTests.setUp(self);self.server=LocalServer(self.svc);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.sessions={};self.login('owner',self.password)
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def events(self,raw):return [json.loads(line) for line in raw.decode().splitlines()]
    def test_stream_requires_current_password_mfa_csrf_and_owner_then_clears_sessions(self):
        backup=self.store.backup();body={'name':backup,'password':self.password}
        self.assertEqual(self.call('/api/backups/restore-stream',dict(body,password='wrong'))[0],403)
        old=self.sessions['owner']['csrf'];self.sessions['owner']['csrf']='invalid'
        try:self.assertEqual(self.call('/api/backups/restore-stream',body)[0],403)
        finally:self.sessions['owner']['csrf']=old
        clock=self.server.auth.clock;self.server.auth.clock=lambda:clock()+600
        try:self.assertEqual(self.call('/api/backups/restore-stream',body)[0],428)
        finally:self.server.auth.clock=clock
        self.svc.create_user({'name':'care','password':self.password,'role':'客服','accounts':[self.account['id']]},self.owner);self.login('care',self.password)
        self.assertEqual(self.call('/api/backups/restore-stream',body,as_user='care')[0],403)
        status,raw=self.call('/api/backups/restore-stream',body);self.assertEqual(status,200);events=self.events(raw)
        self.assertEqual(events[-1]['type'],'result');self.assertTrue(any(e.get('phase')=='validate' for e in events))
        self.assertEqual(self.call('/api/me')[0],403);self.assertEqual(self.call('/api/me',as_user='care')[0],403)
    def test_during_restore_public_status_is_nonblocking_and_business_and_duplicate_restore_rejected(self):
        backup=self.store.backup();entered=threading.Event();release=threading.Event();copy=self.svc.backups.copy_database;result=[]
        def block(source,destination,notify,phase):
            if phase=='stage_copy':entered.set();release.wait(10)
            return copy(source,destination,notify,phase)
        with patch.object(self.svc.backups,'copy_database',side_effect=block):
            worker=threading.Thread(target=lambda:result.append(self.call('/api/backups/restore-stream',{'name':backup,'password':self.password})));worker.start();self.assertTrue(entered.wait(5))
            try:
                status,body=self.call('/api/status');self.assertEqual(status,200);self.assertTrue(body['maintenance']);self.assertEqual(set(body),{'initialized','version','maintenance'})
                self.assertEqual(self.call('/api/me')[0],503);self.assertEqual(self.call('/api/backups/restore-stream',{'name':backup,'password':self.password})[0],503)
            finally:release.set();worker.join(10)
        self.assertEqual(self.events(result[0][1])[-1]['type'],'result')
    def test_streamed_failure_has_error_no_success_and_keeps_live_data(self):
        backup=self.store.backup();current=self.customer('不能丢失');copy=self.svc.backups.copy_database
        def fail(source,destination,notify,phase):
            if phase=='stage_copy':raise sqlite3.OperationalError('PRIVATE_INTERNAL_FAILURE')
            return copy(source,destination,notify,phase)
        with patch.object(self.svc.backups,'copy_database',side_effect=fail):status,raw=self.call('/api/backups/restore-stream',{'name':backup,'password':self.password})
        self.assertEqual(status,200);events=self.events(raw);self.assertEqual(events[-1]['type'],'error');self.assertNotIn(b'PRIVATE_INTERNAL_FAILURE',raw)
        self.assertFalse(any(e['type']=='result' for e in events));self.assertEqual(self.store.get(current['id'])['name'],'不能丢失');self.assertEqual(self.call('/api/me')[0],200)
