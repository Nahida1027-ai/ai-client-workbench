import dataclasses
import datetime as dt
import http.client
import json
import threading
import unittest
from unittest.mock import patch
from app.service import Service
from app.store import now
from app.server import LocalServer,worker_cycle
from tests import test_advanced as fixtures
from tests import test_autocare as auto_fixtures
from tests import mfa_client


class SystemTaskTests(unittest.TestCase):
    setUp=fixtures.AdvancedTests.setUp
    tearDown=fixtures.AdvancedTests.tearDown
    prepared=fixtures.AdvancedTests.prepared
    def source(self,account=None,old=False):
        source=self.svc.save(self.owner,'source',{'account_id':account or self.a['id'],'author_name':'系统权限合成客户','author_id':'fixture-'+str(len(self.store.list('source'))),
            'source_type':'主动咨询记录','content_text':'需要咨询软件安装和交付方式','collection_basis':'合成权限测试',
            'collected_at':(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=90)).isoformat() if old else now()})
        if old:
            source['collected_at']=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=90)).isoformat()
            source=self.store.put('source',source,source['account_id'],source['id'],source['version'])
        return source
    def toggle(self,task,enabled,account=None):
        account=account or self.a['id'];grant=self.svc.systems.grant(account,task)
        return self.svc.systems.update(self.owner,{'task':task,'account_id':account,'enabled':enabled,'version':grant['version'],'password':'advanced-test-password'})
    def test_background_scoring_has_no_owner_dependency_and_audits_distinct_identity(self):
        source=self.source()
        with self.store.connect() as db:db.execute('UPDATE users SET active=0')
        with patch.object(self.svc,'current_user',side_effect=AssertionError('must not borrow member')):
            worker_cycle(self.svc)
        leads=self.store.list('lead');self.assertEqual(len(leads),1);self.assertEqual(leads[0]['owner'],'待分配')
        with self.store.connect() as db:log=db.execute("SELECT * FROM audit WHERE action='lead.analyzed'").fetchone()
        self.assertEqual(log['actor_type'],'system_task');self.assertEqual(log['actor_id'],'system:source.analyze');self.assertEqual(log['account_id'],source['account_id'])
    def test_actor_cannot_be_modified_cloned_reused_for_another_record_or_escalated(self):
        first=self.source();second=self.source();other=self.source(self.b['id'])
        actor=self.svc.systems.issue('source.analyze',self.a['id'],first['id'])
        with self.assertRaises(dataclasses.FrozenInstanceError):actor.task='delivery.dispatch'
        clone=dataclasses.replace(actor,root_id=second['id'])
        for identity,target in ((clone,second),(actor,second),(actor,other)):
            with self.assertRaises(PermissionError):self.svc.analyze(identity,target['id'])
        for attempt in (lambda:self.svc.owner(actor),lambda:self.svc.analyze(actor,first['id'],True),lambda:self.svc.list(actor,'source'),
                        lambda:self.svc.records.page(actor,'source'),lambda:self.svc.delivery.list(actor),lambda:self.svc.action(actor,'review',first['id']),
                        lambda:self.svc.save(actor,'customer',{}),lambda:self.svc.get(dict(actor),first['id'])):
            with self.assertRaises(PermissionError):attempt()
        with self.assertRaises(PermissionError):self.svc.current_user(actor['id'])
        self.assertEqual(self.svc.analyze(actor,first['id'])['account_id'],self.a['id'])
    def test_revocation_pauses_only_that_account_and_reenable_resumes_once(self):
        first=self.source();second=self.source(self.b['id']);actor=self.svc.systems.issue('source.analyze',self.a['id'],first['id'])
        self.toggle('source.analyze',False);worker_cycle(self.svc)
        self.assertEqual([r['source_id'] for r in self.store.list('lead')],[second['id']])
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT status FROM events WHERE aggregate_id=?',(first['id'],)).fetchone()[0],'PAUSED')
        self.toggle('source.analyze',True)
        with self.assertRaises(PermissionError):self.svc.analyze(actor,first['id'])
        worker_cycle(self.svc);worker_cycle(self.svc);self.assertEqual(len(self.store.list('lead')),2)
    def test_restore_keeps_current_revocation_and_invalidates_memory_identities(self):
        source=self.source();actor=self.svc.systems.issue('source.analyze',self.a['id'],source['id']);backup=self.store.backup()
        self.toggle('source.analyze',False);self.svc.backups.restore(self.owner,backup,'advanced-test-password')
        self.assertFalse(self.svc.systems.grant(self.a['id'],'source.analyze')['enabled'])
        with self.assertRaises(PermissionError):self.svc.analyze(actor,source['id'])
        restarted=Service(self.store)
        self.assertFalse(restarted.systems.grant(self.a['id'],'source.analyze')['enabled'])
        with self.assertRaises(PermissionError):restarted.systems.validate(actor)
    def test_import_system_is_delegated_and_cannot_create_arbitrary_sources(self):
        job=self.svc.imports.preview(self.owner,{'account_id':self.a['id'],'basis':'合成批次','text':'content_text\n需要软件安装说明\n'})
        actor=self.svc.systems.issue('source.import',self.a['id'],job['id'],self.owner['id'])
        with self.assertRaises(PermissionError):self.svc.save(actor,'source',{'account_id':self.a['id']})
        self.svc.imports.commit(self.owner,job['id'],job['version']);self.toggle('source.import',False);self.svc.imports.process()
        paused=self.svc.imports.get(self.owner,job['id']);self.assertEqual(paused['status'],'PAUSED');self.assertEqual(self.store.list('source'),[])
        self.toggle('source.import',True);self.svc.imports.control(self.owner,job['id'],'resume');self.svc.imports.process()
        self.assertEqual(len(self.store.list('source')),1)
        with self.store.connect() as db:log=db.execute("SELECT * FROM audit WHERE action='source.saved'").fetchone()
        self.assertEqual(log['actor_id'],'system:source.import');self.assertIn(self.owner['id'],log['detail'])
    def test_revoked_human_submitter_cannot_be_sent_by_system_or_owner(self):
        conv,draft,_=self.prepared();adapter=self.svc.delivery.adapters['抖音']
        staff=self.svc.create_user({'name':'sender','password':'system-test-password','role':'客服','accounts':[self.a['id']]},self.owner)
        # This pre-approved fixture starts with its submitter already assigned.
        with self.store.connect() as db:self.svc.assignments.change(db,self.owner,conv,staff['id'],'合成发送权限测试的初始分派',initial=True)
        job=self.svc.delivery.request(staff,draft['id'])
        with self.store.connect() as db:db.execute("UPDATE users SET accounts='[]' WHERE id=?",(staff['id'],))
        worker_cycle(self.svc);self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'CANCELLED');self.assertEqual(adapter.calls,0)
    def test_task_revocation_after_reservation_cancels_without_network_and_releases_quota(self):
        _,draft,_=self.prepared();job=self.svc.delivery.request(self.owner,draft['id']);actor=self.svc.systems.issue('delivery.dispatch',self.a['id'],job['id'])
        original=self.svc.delivery._update
        def change_grant(db,job_id,status,data):
            original(db,job_id,status,data)
            if status=='RESERVED':db.execute('INSERT OR REPLACE INTO system_grants VALUES (?,?,0,?)',(self.a['id'],'delivery.dispatch','revoked-during-reservation'))
        with patch.object(self.svc.delivery,'_update',side_effect=change_grant):result=self.svc.delivery.dispatch(actor,job['id'])
        self.assertEqual(result['status'],'CANCELLED');self.assertEqual(self.svc.delivery.adapters['抖音'].calls,0)
        with self.store.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM quota_usage WHERE status='RESERVED'").fetchone()[0],0)
    def test_conversation_actor_cannot_review_or_send_manual_drafts_and_optout_is_scoped(self):
        conv,draft,_=self.prepared();actor=self.svc.systems.issue('conversation.evaluate',self.a['id'],conv['id'])
        with self.assertRaises(PermissionError):self.svc.delivery.request(actor,draft['id'])
        with self.assertRaises(PermissionError):self.svc.save(actor,'suppression',{'account_id':self.a['id'],'identity':'another-person'})
        with self.assertRaises(PermissionError):self.svc.action(actor,'approve_draft',draft['id'],{'reason':'not allowed'})
        conv.update(question='不要联系');self.store.put('conversation',conv,conv['account_id'],conv['id'],conv['version'])
        self.svc.autocare.evaluate(actor,conv['id']);suppression=self.store.list('suppression');self.assertEqual(len(suppression),1);self.assertEqual(suppression[0]['identity'],conv['identity'])
    def test_retention_is_account_scoped_and_preserves_converted_customers_even_after_rejection(self):
        expired=self.source(old=True);other=self.source(self.b['id'],old=True);kept=self.source(old=True)
        lead=self.svc.analyze(self.owner,kept['id']);self.svc.action(self.owner,'review',lead['id'],{'status':'已确认','reason':'业务核实有效'})
        customer=self.svc.action(self.owner,'to_customer',lead['id']);self.svc.action(self.owner,'review',lead['id'],{'status':'已排除','reason':'改为人工后续跟进'})
        self.toggle('retention.cleanup',False,self.b['id']);self.svc.retention_cleanup()
        self.assertEqual({r['id'] for r in self.store.list('source')},{other['id'],kept['id']});self.assertEqual(self.store.get(customer['id'])['kind'],'customer')
        actor=self.svc.systems.issue('retention.cleanup',self.a['id'],kept['id'])
        with self.assertRaises(PermissionError):self.svc.delete_record(actor,kept)
    def test_index_backfill_never_processes_an_account_with_revoked_task(self):
        self.source();self.source(self.b['id']);self.toggle('index.rebuild',False,self.b['id'])
        with self.store.connect() as db:db.execute('UPDATE record_index SET search_version=0')
        while self.svc.systems.rebuild_indexes():pass
        with self.store.connect() as db:
            a=db.execute('SELECT count(*) FROM record_index i JOIN records r ON r.id=i.record_id WHERE r.account_id=? AND search_version=0',(self.a['id'],)).fetchone()[0]
            b=db.execute('SELECT count(*) FROM record_index i JOIN records r ON r.id=i.record_id WHERE r.account_id=? AND search_version=0',(self.b['id'],)).fetchone()[0]
        self.assertEqual(a,0);self.assertGreater(b,0)
    def test_http_task_control_requires_owner_password_and_current_revision(self):
        staff=self.svc.create_user({'name':'staff','password':'system-test-password','role':'运营','accounts':[self.a['id']]},self.owner)
        server=LocalServer(self.svc);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();sessions={}
        def call(path,data=None,member='owner'):
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port);session=sessions.setdefault(member,{})
            data=mfa_client.prepare(server,path,data,session)
            connection.request('POST' if data is not None else 'GET',path,json.dumps(data) if data is not None else None,
                {'Origin':server.origin,'Content-Type':'application/json','Cookie':session.get('cookie',''),'X-CSRF':session.get('csrf','')})
            response=connection.getresponse();status=response.status;cookie=response.getheader('Set-Cookie');body=json.loads(response.read());connection.close()
            if cookie:session.update(cookie=cookie.split(';')[0],csrf=body['csrf'])
            if status==200 and path=='/api/login':body=mfa_client.complete_login(server,session,body,data['password'])
            return status,body
        try:
            call('/api/login',{'name':'owner','password':'advanced-test-password'});call('/api/login',{'name':'staff','password':'system-test-password'},'staff')
            self.assertEqual(call('/api/system-tasks?account_id='+self.a['id'],member='staff')[0],403)
            status,tasks=call('/api/system-tasks?account_id='+self.a['id']);self.assertEqual(status,200);self.assertEqual(len(tasks),6)
            data={'account_id':self.a['id'],'task':'source.analyze','enabled':False,'version':'initial','password':'wrong'}
            self.assertEqual(call('/api/system-tasks',data)[0],403);data['password']='advanced-test-password'
            self.assertEqual(call('/api/system-tasks',data)[0],200);self.assertEqual(call('/api/system-tasks',data)[0],400)
            self.assertEqual(call('/api/users',{'name':'illegal-task','role':'系统任务','password':'new-user-password','owner_password':'advanced-test-password'})[0],400)
        finally:server.shutdown();server.server_close();thread.join()


class SystemAutomaticReplyTests(unittest.TestCase):
    setUp=auto_fixtures.AutoCareTests.setUp
    tearDown=auto_fixtures.AutoCareTests.tearDown
    qualify_fixture=auto_fixtures.AutoCareTests.qualify_fixture
    conv=auto_fixtures.AutoCareTests.conv
    def prepare(self):
        self.qualify_fixture();self.svc.delivery.adapters['抖音']=fixtures.FixtureAdapter(limit=20)
        self.svc.autocare.set_mode(self.user,self.account['id'],'自动')
        conv=self.conv(official=True);conv=self.svc.autocare.enable_conversation(self.user,conv['id'])
        self.store.put('permission',{'identity':'test-recipient','purpose':'service_reply','origin':'official','verified':True,
            'status':'有效','application_id':'fixture-app','expires_at':self.future},self.account['id'])
        return conv
    def test_qualified_system_reply_runs_without_owner_and_uses_scoped_system_requester(self):
        conv=self.prepare()
        with self.store.connect() as db:db.execute('UPDATE users SET active=0')
        actor=self.svc.systems.issue('conversation.evaluate',self.account['id'],conv['id'])
        self.svc.autocare.evaluate(actor,conv['id'])
        with self.store.connect() as db:row=db.execute('SELECT * FROM delivery_jobs').fetchone()
        job=self.svc.delivery._decode(row);self.assertEqual(job['status'],'QUEUED');self.assertEqual(job['requester']['kind'],'system')
        dispatcher=self.svc.systems.issue('delivery.dispatch',self.account['id'],job['id'])
        self.assertEqual(self.svc.delivery.dispatch(dispatcher,job['id'])['status'],'ACCEPTED')
        self.assertEqual(self.svc.delivery.adapters['抖音'].calls,1)
        with self.store.connect() as db:
            audit=db.execute("SELECT actor_type,actor_id,account_id FROM audit WHERE action='delivery.accepted' AND target=?",(job['id'],)).fetchone()
        self.assertEqual(tuple(audit),('system_task','system:delivery.dispatch',self.account['id']))
    def test_revoked_automatic_submitter_cannot_execute_an_existing_job(self):
        conv=self.prepare();actor=self.svc.systems.issue('conversation.evaluate',self.account['id'],conv['id'])
        self.svc.autocare.evaluate(actor,conv['id'])
        with self.store.connect() as db:row=db.execute('SELECT * FROM delivery_jobs').fetchone()
        job=self.svc.delivery._decode(row)
        self.svc.systems.update(self.user,{'account_id':self.account['id'],'task':'conversation.evaluate','version':'initial','enabled':False,'password':'autocare-test-password'})
        dispatcher=self.svc.systems.issue('delivery.dispatch',self.account['id'],job['id'])
        self.assertEqual(self.svc.delivery.dispatch(dispatcher,job['id'])['status'],'CANCELLED');self.assertEqual(self.svc.delivery.adapters['抖音'].calls,0)
