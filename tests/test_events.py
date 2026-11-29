import concurrent.futures
import http.client
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from app.store import Store,now,uid
from app.service import Service
from app.server import LocalServer
from tests import test_system_tasks as auto_fixture
from tests import mfa_client


class EventTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':'events-owner-password'})
        self.a=self.svc.save(self.owner,'account',{'name':'A','platform':'B站','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'B','platform':'抖音','business_line':'软件'})
    def tearDown(self):self.tmp.cleanup()
    def source(self,account=None):
        source=self.svc.save(self.owner,'source',{'account_id':account or self.a['id'],'external_id':uid(),'source_type':'主动咨询记录','content_text':'PRIVATE_BODY 软件安装咨询 13812345678','collection_basis':'合成测试资料'})
        with self.store.connect() as db:event_id=db.execute('SELECT id FROM events WHERE aggregate_id=?',(source['id'],)).fetchone()[0]
        return source,event_id
    def failed(self,account=None):
        source,event_id=self.source(account)
        with patch.object(self.svc,'analyze',side_effect=RuntimeError('PRIVATE_EXCEPTION token=SECRET 13812345678')):self.svc.events.run(event_id)
        return source,event_id
    def info(self,event_id,user=None):return self.svc.events.history(user or self.owner,event_id)['event']
    def retry(self,event_id,user=None,password='events-owner-password',version=None):
        return self.svc.events.retry(user or self.owner,{'id':event_id,'version':version or self.info(event_id,user)['version'],'reason':'已核对原记录及本机存储，重新执行此次处理','password':password})
    def test_failed_history_hides_payload_and_exception_and_retry_is_audited(self):
        source,event_id=self.failed();event=self.info(event_id);self.assertEqual(event['status'],'FAILED');self.assertTrue(event['retry_allowed'])
        text=json.dumps(self.svc.events.history(self.owner,event_id),ensure_ascii=False)
        for private in ('PRIVATE_BODY','PRIVATE_EXCEPTION','SECRET','13812345678','payload','basis'):self.assertNotIn(private,text)
        self.retry(event_id);self.svc.events.run(event_id);history=self.svc.events.history(self.owner,event_id)
        self.assertEqual(history['event']['status'],'DONE');self.assertEqual(len(history['runs']),2);self.assertEqual(len(history['retries']),1)
        with self.store.connect() as db:self.assertEqual(db.execute("SELECT account_id FROM audit WHERE action='event.retry_requested'").fetchone()[0],self.a['id'])
    def test_failure_after_committed_score_replays_exact_effect_once(self):
        source,event_id=self.source();original=self.svc.analyze
        def committed_then_crashed(*args,**kwargs):
            # Scoring audit now commits with the effect. Fail only AFTER the
            # scoring transaction has returned, before the event is marked done.
            original(*args,**kwargs)
            raise RuntimeError('synthetic crash after effect')
        with patch.object(self.svc,'analyze',side_effect=committed_then_crashed):self.svc.events.run(event_id)
        self.assertEqual(self.info(event_id)['status'],'FAILED');lead=self.store.list('lead')[0];self.assertEqual(len(lead['score_history']),1)
        version=self.info(event_id)['version'];self.retry(event_id,version=version)
        with self.assertRaises(ValueError):self.retry(event_id,version=version)
        self.svc.events.run(event_id);self.svc.events.run(event_id)
        self.assertEqual(len(self.store.list('lead')),1);self.assertEqual(self.store.get(lead['id'])['version'],lead['version'])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE type='lead.scored.v1'").fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM score_evaluations WHERE lead_id=?',(lead['id'],)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action='lead.analyzed'").fetchone()[0],1)
    def test_concurrent_retry_has_single_winner(self):
        _,event_id=self.failed();version=self.info(event_id)['version']
        def submit():
            try:self.retry(event_id,version=version);return True
            except ValueError:return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:self.assertEqual(sum(pool.map(lambda _:submit(),range(2))),1)
        self.assertEqual(len(self.svc.events.history(self.owner,event_id)['retries']),1)
    def test_scope_role_revocation_and_background_task_grant(self):
        source,event_id=self.failed();_,other=self.failed(self.b['id'])
        staff=self.svc.create_user({'name':'staff','password':'events-staff-password','role':'运营','accounts':[self.a['id']]},self.owner)
        care=self.svc.create_user({'name':'care','password':'events-care-password','role':'客服','accounts':[self.a['id']]},self.owner)
        auditor=self.svc.create_user({'name':'audit','password':'events-audit-password','role':'审计只读','accounts':[self.a['id']]},self.owner)
        knowledge=self.svc.create_user({'name':'knowledge','password':'events-knowledge-password','role':'知识管理员','accounts':[self.a['id']]},self.owner)
        self.assertEqual([e['id'] for e in self.svc.events.page(staff)['items']],[event_id]);self.assertEqual(self.svc.events.page(care)['items'],[])
        for member,target in ((staff,other),(care,event_id),(knowledge,event_id)):
            with self.assertRaises(PermissionError):self.svc.events.history(member,target)
        self.assertFalse(self.info(event_id,auditor)['retry_allowed'])
        with self.assertRaises(PermissionError):self.retry(event_id,auditor)
        actor=self.svc.systems.issue('source.analyze',self.a['id'],source['id'])
        with self.assertRaises(PermissionError):self.svc.events.page(actor)
        self.svc.systems.update(self.owner,{'account_id':self.a['id'],'task':'source.analyze','version':'initial','enabled':False,'password':'events-owner-password'})
        self.assertFalse(self.info(event_id)['retry_allowed'])
        with self.assertRaises(ValueError):self.retry(event_id)
    def test_changed_evidence_and_revoked_replay_requester_are_cancelled(self):
        source,event_id=self.failed();self.retry(event_id)
        self.store.put('source',dict(source,content_text='本次来源已改变'),source['account_id'],source['id'],source['version'])
        self.svc.events.run(event_id);self.assertEqual(self.info(event_id)['code'],'INPUT_CHANGED');self.assertEqual(self.store.list('lead'),[])
        _,event_id=self.failed();staff=self.svc.create_user({'name':'staff','password':'events-staff-password','role':'运营','accounts':[self.a['id']]},self.owner)
        self.retry(event_id,staff,'events-staff-password')
        with self.store.connect() as db:db.execute('UPDATE users SET active=0 WHERE id=?',(staff['id'],))
        self.svc.events.run(event_id);self.assertEqual(self.info(event_id)['code'],'REPLAY_PERMISSION_CHANGED');self.assertEqual(self.store.list('lead'),[])
    def test_startup_recovery_and_restore_do_not_revive_old_failed_work(self):
        _,event_id=self.failed();backup=self.store.backup();self.retry(event_id)
        with self.store.connect() as db:
            db.execute("UPDATE events SET status='PROCESSING' WHERE id=?",(event_id,));db.execute("UPDATE event_meta SET token='simulated-crash' WHERE event_id=?",(event_id,))
            db.execute('INSERT INTO event_runs VALUES (?,?,?,?,?,?,?,?)',(uid(),event_id,self.a['id'],2,'PROCESSING','',now(),''))
        self.svc.events.recover();self.assertEqual(self.info(event_id)['status'],'PENDING')
        self.assertEqual(self.svc.events.history(self.owner,event_id)['runs'][0]['status'],'INTERRUPTED')
        self.svc.events.run(event_id);self.assertEqual(len(self.store.list('lead')),1)
        self.svc.backups.restore(self.owner,backup,'events-owner-password')
        self.assertEqual(self.info(event_id)['status'],'CANCELLED');self.assertEqual(self.info(event_id)['code'],'RESTORED')
        with self.assertRaises(ValueError):self.retry(event_id)
    def test_deletion_purges_event_history_and_legacy_unsupported_missing_targets_cannot_replay(self):
        source,event_id=self.failed();self.retry(event_id);self.svc.delete_record(self.owner,source)
        for table in ('events','event_meta','event_runs','event_retries'):
            with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        with self.assertRaises(ValueError):self.info(event_id)
        source,legacy=self.source()
        with self.store.connect() as db:db.execute("UPDATE events SET status='FAILED' WHERE id=?",(legacy,))
        self.assertFalse(self.info(legacy)['retry_allowed'])
        with self.assertRaises(ValueError):self.retry(legacy)
        self.store.event('delivery.unknown',source['id']);self.store.event('source.ingested.v1','deleted-id');self.svc.events.process()
        with self.store.connect() as db:self.assertEqual(db.execute("SELECT status FROM events WHERE aggregate_id='deleted-id'").fetchone()[0],'CANCELLED')
        notifications=self.svc.events.page(self.owner,status='DONE')['items'];self.assertEqual(notifications[0]['code'],'UNSUPPORTED');self.assertFalse(notifications[0]['retry_allowed'])
    def test_paging_binds_scope_filter_and_member(self):
        source,event_id=self.source()
        for _ in range(34):self.store.event('source.ingested.v1',source['id'])
        result=self.svc.events.page(self.owner,status='PENDING',limit=10);seen=[e['id'] for e in result['items']];cursor=result['next_cursor']
        with self.assertRaises(ValueError):self.svc.events.page(self.owner,status='FAILED',cursor=cursor)
        with self.assertRaises(ValueError):self.svc.events.page(self.owner,status='PENDING',account_id=self.a['id'],cursor=cursor)
        while result['has_more']:
            result=self.svc.events.page(self.owner,status='PENDING',cursor=result['next_cursor'],limit=10);seen.extend(e['id'] for e in result['items'])
        self.assertEqual(len(seen),35);self.assertEqual(len(set(seen)),35)
    def test_http_requires_session_csrf_password_current_version_and_contract(self):
        _,event_id=self.failed();server=LocalServer(self.svc);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();session={}
        def call(path,data=None,csrf=None):
            data=mfa_client.prepare(server,path,data,session)
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port)
            connection.request('POST' if data is not None else 'GET',path,json.dumps(data) if data is not None else None,{'Origin':server.origin,'Content-Type':'application/json','Cookie':session.get('cookie',''),'X-CSRF':session.get('csrf','') if csrf is None else csrf})
            response=connection.getresponse();status=response.status;cookie=response.getheader('Set-Cookie');body=json.loads(response.read());connection.close()
            if cookie:session.update(cookie=cookie.split(';')[0],csrf=body['csrf'])
            if status==200 and path=='/api/login':body=mfa_client.complete_login(server,session,body,data['password'])
            return status,body
        try:
            self.assertEqual(call('/api/events')[0],403);call('/api/login',{'name':'owner','password':'events-owner-password'})
            self.assertEqual(call('/api/events')[0],200);self.assertEqual(call('/api/events/history?id='+event_id)[0],200)
            payload={'id':event_id,'version':self.info(event_id)['version'],'reason':'已核对本机问题，重新排队处理','password':'wrong'}
            self.assertEqual(call('/api/events/retry',payload,csrf='wrong')[0],403);self.assertEqual(call('/api/events/retry',payload)[0],403)
            payload['password']='events-owner-password';self.assertEqual(call('/api/events/retry',payload)[0],200);self.assertEqual(call('/api/events/retry',payload)[0],400)
            self.assertTrue({'/api/events','/api/events/history','/api/events/retry'}<=set(call('/api/openapi.json')[1]['paths']))
        finally:server.shutdown();server.server_close();thread.join()


class AutomaticEventTests(unittest.TestCase):
    setUp=auto_fixture.SystemAutomaticReplyTests.setUp
    tearDown=auto_fixture.SystemAutomaticReplyTests.tearDown
    qualify_fixture=auto_fixture.SystemAutomaticReplyTests.qualify_fixture
    conv=auto_fixture.SystemAutomaticReplyTests.conv
    prepare=auto_fixture.SystemAutomaticReplyTests.prepare
    def test_auto_failure_after_draft_then_after_queue_reuses_effect_and_unknown_is_never_resent(self):
        conv=self.prepare()
        with self.store.connect() as db:event_id=db.execute('SELECT id FROM events WHERE aggregate_id=?',(conv['id'],)).fetchone()[0]
        with patch.object(self.svc.delivery,'request',side_effect=RuntimeError('synthetic gap after draft')):self.svc.events.run(event_id)
        info=self.svc.events.history(self.user,event_id)['event'];self.assertEqual(info['status'],'FAILED');self.assertEqual(len(self.store.list('draft')),1)
        def retry():
            info=self.svc.events.history(self.user,event_id)['event'];self.svc.events.retry(self.user,{'id':event_id,'version':info['version'],'reason':'合成故障已排查，继续处理同一条事件','password':'autocare-test-password'})
        retry();original=self.svc.delivery.request
        def request(*args,**kwargs):original(*args,**kwargs);raise RuntimeError('synthetic gap after queue')
        with patch.object(self.svc.delivery,'request',side_effect=request):self.svc.events.run(event_id)
        jobs=self.svc.delivery.list(self.user);self.assertEqual(len(jobs),1)
        adapter=self.svc.delivery.adapters['抖音'];sends=[];adapter.send=lambda *args: sends.append(1) or {'status':'UNKNOWN'}
        self.assertEqual(self.svc.delivery.dispatch(self.user,jobs[0]['id'])['status'],'UNKNOWN')
        retry();self.svc.events.run(event_id);self.svc.events.run(event_id)
        self.assertEqual(self.svc.events.history(self.user,event_id)['event']['status'],'DONE')
        self.assertEqual(len(self.store.list('draft')),1);self.assertEqual(len(self.svc.delivery.list(self.user)),1)
        self.assertEqual(self.svc.delivery.list(self.user)[0]['status'],'UNKNOWN')
        self.svc.delivery.dispatch(self.user,jobs[0]['id']);self.assertEqual(len(sends),1)
        self.assertEqual(len([e for e in self.store.list('auto_eval') if e.get('conversation_id')==conv['id']]),1)
