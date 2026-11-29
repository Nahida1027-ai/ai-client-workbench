import concurrent.futures
import datetime as dt
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from app.service import Service
from app.store import Store,now
from tests import test_advanced as fixtures


class AssignmentTests(unittest.TestCase):
    password='assignment-test-password'
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':self.password})
        self.a=self.svc.save(self.owner,'account',{'name':'合成抖音账号','platform':'抖音','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'合成B站账号','platform':'B站','business_line':'软件'})
        self.care=self.member('care');self.other=self.member('other');self.ops=self.member('operator','运营')
        self.future=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=10)).isoformat()
    def tearDown(self):self.tmp.cleanup()
    def member(self,name,role='客服',accounts=None):
        return self.svc.create_user({'name':name,'password':self.password,'role':role,'accounts':accounts or [self.a['id']]},self.owner)
    def conv(self,name='合成私密咨询',actor=None,account=None,**extra):
        return self.svc.save(actor or self.owner,'conversation',dict(account_id=account or self.a['id'],
          name=name,identity='subject-'+name,question='项目交付细节 '+name,basis='合成分派权限测试',inbound_at=now(),**extra))
    def assignment(self,conv,target,actor=None,**extra):
        latest=self.svc.get(self.owner,conv['id'])
        with self.store.connect() as db:info=self.svc.assignments.info(latest,db)
        data=dict(conversation_id=conv['id'],conversation_version=latest['version'],assignment_version=info['revision'],
          assignee_id=target['id'] if isinstance(target,dict) else target,reason='合成测试核对后的会话分派',reauth_password=self.password)
        data.update(extra);return self.svc.assignments.assign(actor or self.owner,data)
    def job(self,conv,status='RESERVED'):
        draft=self.svc.create_draft(self.owner,self.svc.get(self.owner,conv['id']))
        job=self.svc.delivery.request(self.owner,draft['id'])
        with self.store.connect() as db:
            db.execute('UPDATE delivery_jobs SET status=? WHERE id=?',(status,job['id']))
            db.execute('INSERT INTO quota_usage VALUES (?,?,1,?)',('synthetic',job['id'],'RESERVED'))
        return self.svc.delivery.get(self.owner,job['id']),draft

    def test_unassigned_legacy_and_operator_created_conversations_are_invisible_to_care(self):
        conv=self.conv()
        with self.assertRaises(PermissionError):self.svc.get(self.care,conv['id'])
        self.assertEqual(self.svc.list(self.care,'conversation'),[])
        self.assertEqual(self.svc.records.page(self.care,'conversation')['total'],0)
        self.assertEqual(self.svc.get(self.ops,conv['id'])['id'],conv['id'])
        self.assertEqual(self.svc.assignments.public(self.owner,conv)['assignment']['assignee_id'],'')
    def test_public_assignment_opaque_controls_survive_contact_minimisation(self):
        conv=self.assignment(self.conv(),self.care)
        with self.store.connect() as db:
            db.execute('UPDATE conversation_assignments SET revision=? WHERE conversation_id=?',('13812345678opaque',conv['id']))
            db.execute('UPDATE users SET name=? WHERE id=?',('客服13812345678',self.care['id']))
        value=self.svc.public_response(self.owner,conv)
        self.assertEqual(value['assignment']['assignee_id'],self.care['id'])
        self.assertEqual(value['assignment']['version'],'13812345678opaque')
        self.assertNotIn('13812345678',value['assignment']['assignee_name'])
        # An untrusted provider's similarly named nested field remains business data.
        business=self.svc.public_response(self.owner,{'kind':'model_run','id':'synthetic-run','usage':{'version':'13812345678'}})
        self.assertNotIn('13812345678',business['usage']['version'])
    def test_care_manual_creation_is_atomic_self_assignment_and_cannot_choose_other_member(self):
        conv=self.conv(actor=self.care,assignment={'assignee_id':self.other['id']})
        self.assertEqual(self.svc.get(self.care,conv['id'])['id'],conv['id'])
        self.assertEqual(self.svc.assignments.public(self.owner,conv)['assignment']['assignee_id'],self.care['id'])
        self.assertEqual(len(self.svc.assignments.history(self.care,conv['id'])),1)
        self.assertEqual(len(self.svc.list(self.care,'activity')),1)
        with self.assertRaises(PermissionError):self.assignment(conv,self.care,self.care)
        with patch.object(self.svc.assignments,'initial',side_effect=ValueError('fixture rollback')):
            with self.assertRaises(ValueError):self.conv('必须回滚',self.care)
        self.assertFalse(any(r['name']=='必须回滚' for r in self.store.list('conversation')))
    def test_assignment_requires_both_versions_eligible_target_account_and_own_password(self):
        conv=self.conv();invalid=self.member('other-account',accounts=[self.b['id']]);audit=self.member('audit','审计只读')
        for data in ({'assignment_version':'stale'},{'conversation_version':-1},{'reauth_password':'wrong'},
                     {'assignee_id':invalid['id']},{'assignee_id':audit['id']},{'reason':'短'}):
            with self.assertRaises((PermissionError,ValueError)):self.assignment(conv,self.care,**data)
        with self.assertRaises(PermissionError):self.assignment(self.conv('异账号',account=self.b['id']),self.care,self.ops)
        candidates=self.svc.assignments.candidates(self.ops,self.a['id'])
        self.assertEqual(set(candidates[0]),{'id','name','role'})
        self.assertNotIn(invalid['id'],[r['id'] for r in candidates]);self.assertNotIn(audit['id'],[r['id'] for r in candidates])
        with self.assertRaises(PermissionError):self.svc.assignments.candidates(self.care,self.a['id'])
    def test_concurrent_assignment_only_one_stale_form_can_win(self):
        conv=self.conv()
        with self.store.connect() as db:version=self.svc.assignments.info(conv,db)['revision']
        def submit(target):
            try:self.assignment(conv,target,conversation_version=conv['version'],assignment_version=version);return True
            except ValueError:return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(submit,[self.care,self.other]))
        self.assertEqual(sum(results),1);self.assertEqual(len(self.svc.assignments.history(self.owner,conv['id'])),1)
    def test_all_related_reads_pages_search_counts_events_and_iterator_follow_assignment(self):
        own=self.assignment(self.conv('只属于甲'),self.care);hidden=self.assignment(self.conv('只属于乙'),self.other)
        own_draft=self.svc.create_draft(self.owner,own);hidden_draft=self.svc.create_draft(self.owner,hidden)
        own_eval=self.svc.autocare.evaluate(self.owner,own['id']);hidden_eval=self.svc.autocare.evaluate(self.owner,hidden['id'])
        own_job,_=self.job(own);hidden_job,_=self.job(hidden)
        for kind,yes,no in [('conversation',own,hidden),('draft',own_draft,hidden_draft),('auto_eval',own_eval,hidden_eval),('delivery',own_job,hidden_job)]:
            getter=self.svc.delivery.get if kind=='delivery' else self.svc.get
            self.assertEqual(getter(self.care,yes['id'])['id'],yes['id'])
            with self.assertRaises(PermissionError):getter(self.care,no['id'])
            visible=self.svc.records.page(self.care,kind,limit=1)
            all_own=list(self.svc.records.iter_all(self.care,kind))
            self.assertEqual(visible['total'],len(all_own));self.assertNotIn(no['id'],[r['id'] for r in all_own])
        self.assertEqual(self.svc.records.page(self.care,'conversation',query='只属于乙')['items'],[])
        self.assertTrue(all(a['conversation_id']==own['id'] for a in self.svc.list(self.care,'activity')))
        events=self.svc.events.page(self.care,status='')['items']
        self.assertEqual({e['aggregate_id'] for e in events},{own['id']})
        with self.store.connect() as db:event=db.execute('SELECT id FROM events WHERE aggregate_id=?',(hidden['id'],)).fetchone()[0]
        with self.assertRaises(PermissionError):self.svc.events.history(self.care,event)
        self.assertEqual([j['id'] for j in self.svc.delivery.list(self.care)],[own_job['id']])
        self.assertEqual(self.svc.analytics.report(self.care)['delivery_states'],{'RESERVED':1})
    def test_transfer_invalidates_cursors_prior_reads_writes_drafts_and_requester(self):
        conv=self.assignment(self.conv(),self.care);self.conv('本人另一咨询',self.care)
        page=self.svc.records.page(self.care,'conversation',limit=1);self.assertTrue(page['has_more'])
        draft=self.svc.create_draft(self.care,conv);job=self.svc.delivery.request(self.care,draft['id'])
        changed=self.assignment(conv,self.other,self.ops)
        self.assertEqual(changed['control_version'],conv['control_version']+1);self.assertEqual(changed['mode'],'人工接管')
        with self.assertRaises(ValueError):self.svc.records.page(self.care,'conversation',cursor=page['next_cursor'],limit=1)
        for action in ('draft','takeover','release'):
            with self.assertRaises(PermissionError):self.svc.action(self.care,action,conv['id'])
        with self.assertRaises(PermissionError):self.svc.action(self.care,'approve_draft',draft['id'],{'reason':'不应批准旧处理人的草稿'})
        with self.assertRaises(PermissionError):self.svc.save(self.care,'conversation',conv,conv['id'],conv['version'])
        with self.assertRaises(PermissionError):self.svc.delivery.request(self.care,draft['id'])
        with self.assertRaises(PermissionError):self.svc.systems.check_requester(job)
        with self.assertRaises(PermissionError):self.svc.assignments.history(self.care,conv['id'])
        self.assertTrue(any('控制版本' in r for r in self.svc.delivery.reasons(self.other,draft)))
    def test_transfer_cancels_only_its_queued_reserved_jobs_even_without_legacy_relation(self):
        conv=self.assignment(self.conv(),self.care);other=self.assignment(self.conv('别的会话'),self.care)
        queued,draft=self.job(conv,'QUEUED');reserved,_=self.job(conv);calling,_=self.job(conv,'CALLING');unknown,_=self.job(conv,'UNKNOWN');unrelated,_=self.job(other)
        with self.store.connect() as db:db.execute('DELETE FROM conversation_access WHERE record_id=?',(draft['id'],))
        self.assignment(conv,self.other)
        for job in (queued,reserved):self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'CANCELLED')
        for job,status in ((calling,'CALLING'),(unknown,'UNKNOWN'),(unrelated,'RESERVED')):self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],status)
        with self.store.connect() as db:
            for job in (queued,reserved):self.assertEqual(db.execute('SELECT status FROM quota_usage WHERE job_id=?',(job['id'],)).fetchone()[0],'RELEASED')
    def test_same_assignee_is_noop_and_unassignment_revokes_access(self):
        conv=self.assignment(self.conv(),self.care);job,_=self.job(conv)
        repeated=self.assignment(conv,self.care)
        self.assertEqual(repeated['version'],conv['version']);self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'RESERVED')
        self.assignment(conv,'')
        with self.assertRaises(PermissionError):self.svc.get(self.care,conv['id'])
        self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'CANCELLED')
    def test_member_revocation_and_reactivation_do_not_resurrect_assignments(self):
        for name,change in [('disable',{'active':False}),('scope',{'accounts':[]}),('role',{'role':'审计只读'})]:
            member=self.member(name);conv=self.assignment(self.conv(name),member);job,_=self.job(conv)
            data=dict(id=member['id'],role='客服',active=True,accounts=[self.a['id']],password=self.password);data.update(change)
            self.svc.access.update_member(self.owner,data)
            self.assertEqual(self.svc.assignments.public(self.owner,self.svc.get(self.owner,conv['id']))['assignment']['assignee_id'],'')
            self.assertEqual(self.svc.delivery.get(self.owner,job['id'])['status'],'CANCELLED')
            self.svc.access.update_member(self.owner,dict(id=member['id'],role='客服',active=True,accounts=[self.a['id']],password=self.password))
            with self.assertRaises(PermissionError):self.svc.get(self.svc.current_user(member['id']),conv['id'])
    def test_restore_preserves_current_assignment_and_current_unassignment(self):
        conv=self.assignment(self.conv(),self.care);backup=self.store.backup()
        current=self.assignment(conv,self.other)
        with self.store.connect() as db:revision=self.svc.assignments.info(current,db)['revision']
        self.svc.backups.restore(self.owner,backup,self.password)
        restored=self.svc.get(self.other,conv['id'])
        with self.store.connect() as db:self.assertNotEqual(self.svc.assignments.info(restored,db)['revision'],revision)
        with self.assertRaises(PermissionError):self.svc.get(self.care,conv['id'])
        self.assignment(restored,'');self.svc.backups.restore(self.owner,backup,self.password)
        for member in (self.care,self.other):
            with self.assertRaises(PermissionError):self.svc.get(member,conv['id'])
    def test_restore_does_not_assign_historically_restored_conversation_missing_current_relation(self):
        conv=self.assignment(self.conv(),self.care);backup=self.store.backup()
        with self.store.connect() as db:db.execute('DELETE FROM conversation_assignments WHERE conversation_id=?',(conv['id'],))
        self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.svc.assignments.public(self.owner,self.svc.get(self.owner,conv['id']))['assignment']['assignee_id'],'')
    def test_old_schema_relation_backfill_is_fail_closed_and_does_not_auto_assign(self):
        conv=self.conv();draft=self.svc.create_draft(self.owner,conv);hidden=self.conv('不应自动领取')
        with self.store.connect() as db:
            for table in ('conversation_assignments','conversation_access','assignment_history','care_access_epochs'):db.execute('DROP TABLE '+table)
            db.execute("DELETE FROM index_config WHERE key='conversation_format'");db.execute('PRAGMA user_version=8')
        self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.assignment(conv,self.care)
        pending=self.svc.records.page(self.care,'draft');self.assertFalse(pending['search_ready']);self.assertIsNone(pending['total'])
        self.assertEqual(self.svc.get(self.care,draft['id'])['id'],draft['id'])
        while self.store.query.rebuild(limit=100):pass
        self.assertEqual(self.svc.records.page(self.care,'draft')['total'],1)
        with self.assertRaises(PermissionError):self.svc.get(self.care,hidden['id'])
    def test_customer_identity_links_do_not_grant_conversation_access(self):
        hidden=self.assignment(self.conv(),self.other)
        customer=self.store.put('customer',{'name':'共享CRM客户','identity':hidden['identity'],'stage':'需求确认','contact':'13812345678'},self.a['id'])
        self.assertEqual(self.svc.get(self.care,customer['id'])['id'],customer['id'])
        with self.assertRaises(PermissionError):self.svc.get(self.care,hidden['id'])
        self.assertFalse(self.svc.access.can_reveal(self.care))
    def test_contact_policy_writes_require_own_subject_and_cannot_move_existing_suppression(self):
        conv=self.assignment(self.conv(),self.care)
        data={'account_id':self.a['id'],'identity':conv['identity'],'scope':'此账号所有用途','reason':'接收对象明确要求停止联系'}
        record=self.svc.save(self.care,'suppression',data)
        with self.assertRaises(PermissionError):self.svc.save(self.care,'suppression',data,record['id'],record['version'])
        with self.assertRaises(ValueError):self.svc.save(self.owner,'suppression',dict(data,identity='moved'),record['id'],record['version'])
        with self.assertRaises(PermissionError):self.svc.delivery.permissions(self.other,{'account_id':self.a['id'],'identity':conv['identity'],'evidence':'无权登记其他处理人的许可证据','expires_at':self.future})
        self.assignment(conv,self.other)
        with self.assertRaises(PermissionError):self.svc.save(self.care,'suppression',data)
    def test_delayed_remote_draft_after_transfer_is_not_saved_or_returned(self):
        conv=self.assignment(self.conv(),self.care);entered=threading.Event();release=threading.Event()
        knowledge={'id':'synthetic-doc','version':1,'title':'合成知识','chunk_id':'synthetic-chunk','part':1,'content':'合成可用答复'}
        def model(*args,**kwargs):
            entered.set();self.assertTrue(release.wait(10));return {'answer':'不应向旧客服返回的草稿','knowledge_ids':['synthetic-doc'],'needs_human':False}
        with patch.object(self.svc.knowledge,'search',return_value=[knowledge]),patch('app.service.model_call',side_effect=model):
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(self.svc.create_draft,self.care,conv,True)
                self.assertTrue(entered.wait(5))
                try:self.assignment(conv,self.other)
                finally:release.set()
                with self.assertRaises(PermissionError):future.result(timeout=10)
        self.assertEqual(self.store.list('draft'),[])
    def test_late_accepted_receipt_survives_transfer_without_second_call(self):
        conv,draft,_=fixtures.AdvancedTests.prepared(self)
        conv=self.assignment(conv,self.care);self.svc.action(self.care,'release',conv['id'])
        draft=self.svc.create_draft(self.care,self.svc.get(self.care,conv['id']))
        draft=self.svc.action(self.care,'approve_draft',draft['id'],{'reason':'合成测试当前处理人的审核'})
        job=self.svc.delivery.request(self.care,draft['id']);adapter=self.svc.delivery.adapters['抖音']
        def send(*args,**kwargs):
            adapter.calls+=1;self.assignment(conv,self.other);return {'status':'ACCEPTED','message_id':'synthetic-late-receipt'}
        with patch.object(adapter,'send',side_effect=send):
            self.assertEqual(self.svc.delivery.dispatch(self.owner,job['id'])['status'],'ACCEPTED')
            self.assertEqual(self.svc.delivery.dispatch(self.owner,job['id'])['status'],'ACCEPTED')
        self.assertEqual(adapter.calls,1)
        with self.assertRaises(PermissionError):self.svc.delivery.get(self.care,job['id'])
        self.assertEqual(self.svc.delivery.get(self.other,job['id'])['external_message_id'],'synthetic-late-receipt')
