import concurrent.futures
import json
import tempfile
import unittest
import uuid
from unittest.mock import patch
from app.privacy import public_record
from app.service import Service
from app.store import Store,uid,now


class LeadOperationTests(unittest.TestCase):
    password='lead-operations-test-password'
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.svc=Service(self.store)
        self.owner=self.svc.create_user({'name':'owner','password':self.password})
        self.a=self.svc.save(self.owner,'account',{'name':'甲账号','platform':'抖音','business_line':'软件'})
        self.b=self.svc.save(self.owner,'account',{'name':'乙账号','platform':'B站','business_line':'软件'})
        self.ops=self.member('operator','运营');self.care=self.member('care','客服')
    def tearDown(self):self.tmp.cleanup()
    def member(self,name,role,accounts=None):
        return self.svc.create_user({'name':name,'password':self.password,'role':role,'accounts':accounts if accounts is not None else [self.a['id']]},self.owner)
    def lead(self,name='合成线索',account=None,**extra):
        return self.store.put('lead',dict(name=name,identity='synthetic-'+name,summary='上海咨询软件交付方式',status='待复核',grade='A',score=80,owner='历史文字负责人',**extra),account or self.a['id'])
    def body(self,records,operation='assign',**extra):
        data=dict(command_id=str(uuid.uuid4()),items=[{'id':r['id'],'version':r['version']} for r in records],operation=operation,
          reason='合成测试核对全部记录后内部处理',reauth_password=self.password)
        data.update(extra);return data
    def apply(self,records,operation='assign',actor=None,**extra):return self.svc.leadops.apply(actor or self.owner,self.body(records,operation,**extra))
    def current(self,lead):return self.store.get(lead['id'])
    def counts(self):
        with self.store.connect() as db:
            return {table:db.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('records','dedup','audit','lead_commands','lead_command_items','delivery_jobs','conversation_assignments')}
    def rule(self):
        rule=self.svc.save(self.owner,'rule',{'account_id':self.a['id'],'title':'合成跟进','trigger':'确认A级线索','action':'创建跟进任务','owner':'运营','due_minutes':30})
        return self.svc.action(self.owner,'toggle_rule',rule['id']) if not rule.get('enabled') else rule
    def access(self,member,**extra):
        data=dict(id=member['id'],role=member['role'],active=True,accounts=[self.a['id']],password=self.password);data.update(extra)
        return self.svc.access.update_member(self.owner,data)

    def test_all_roles_and_system_actor_boundary(self):
        lead=self.lead()
        for user in (self.care,self.member('knowledge','知识管理员'),self.member('auditor','审计只读')):
            with self.assertRaises(PermissionError):self.apply([lead],actor=user,owner_id=self.care['id'])
            with self.assertRaises(PermissionError):self.svc.leadops.candidates(user,[self.a['id']])
        actor=self.svc.systems.issue('source.analyze',self.a['id'],lead['id'])
        with self.assertRaises(PermissionError):self.apply([lead],actor=actor,owner_id=self.care['id'])
        self.assertEqual(self.apply([lead],actor=self.ops,owner_id=self.care['id'])['changed'],1)
    def test_candidates_are_intersection_and_do_not_expose_authentication(self):
        both=self.member('both','客服',[self.a['id'],self.b['id']]);disabled=self.member('disabled','客服',[self.a['id'],self.b['id']]);self.access(disabled,active=False)
        self.member('audit','审计只读',[self.a['id'],self.b['id']])
        values=self.svc.leadops.candidates(self.owner,[self.a['id'],self.b['id']]);self.assertEqual({v['id'] for v in values},{both['id'],self.owner['id']})
        self.assertTrue(all(set(v)=={'id','name','role'} for v in values))
        with self.assertRaises(PermissionError):self.svc.leadops.candidates(self.ops,[self.b['id']])
        with self.assertRaises(ValueError):self.svc.leadops.candidates(self.owner,[])
    def test_request_limits_duplicate_rows_and_nonlead_rejected(self):
        lead=self.lead();base=self.body([lead],owner_id=self.care['id'])
        invalid=[dict(base,command_id='invalid'),dict(base,items=[]),dict(base,items=base['items']*2),dict(base,items=[{'id':lead['id'],'version':True}]),
          dict(base,reason='太短'),dict(base,reason=123456789),dict(base,operation='send'),self.body([self.a],owner_id=self.care['id'])]
        invalid.append(dict(base,items=[{'id':str(i),'version':1} for i in range(101)]))
        for data in invalid:
            with self.subTest(data=data['operation']),self.assertRaises(ValueError):self.svc.leadops.apply(self.owner,data)
        self.assertEqual(self.current(lead)['version'],lead['version']);self.assertEqual(self.counts()['lead_commands'],0)
    def test_every_account_and_target_are_validated_before_batch_changes(self):
        a=self.lead('甲');b=self.lead('乙',self.b['id']);before=self.counts()
        with self.assertRaises(PermissionError):self.apply([a,b],actor=self.ops,owner_id=self.care['id'])
        with self.assertRaises(ValueError):self.apply([a,b],owner_id=self.care['id'])
        with self.assertRaises(ValueError):self.apply([a],owner_id=self.member('knowledge','知识管理员')['id'])
        with self.assertRaises((ValueError,PermissionError)):self.apply([a],owner_id=self.care['id'],reauth_password='wrong-password')
        self.assertEqual(self.current(a)['version'],1);self.assertEqual(self.current(b)['version'],1)
        self.assertEqual(self.counts()['lead_commands'],before['lead_commands'])
    def test_stale_one_rolls_back_every_row_and_success_count(self):
        a=self.lead('甲');b=self.lead('乙');self.store.put('lead',dict(b,summary='其他人先修改'),b['account_id'],b['id'],b['version']);before=self.counts()
        with self.assertRaisesRegex(ValueError,'整批未执行'):self.apply([a,b],owner_id=self.care['id'])
        self.assertEqual(self.current(a)['version'],1);self.assertEqual(self.counts(),before)
    def test_assign_noop_and_explicit_unassign_without_contact_rights(self):
        lead=self.lead();conv=self.svc.save(self.owner,'conversation',{'account_id':self.a['id'],'identity':lead['identity'],'name':lead['name'],'question':'咨询软件','basis':'合成测试'})
        before=self.counts();self.apply([lead],owner_id=self.care['id']);current=self.current(lead)
        self.assertEqual(current['owner_id'],self.care['id']);self.assertEqual(current['owner'],'care');self.assertEqual(len(current['work_history']),1)
        self.assertEqual(self.apply([current],owner_id=self.care['id'])['changed'],0);self.assertEqual(self.current(lead)['version'],current['version'])
        with self.assertRaises(PermissionError):self.svc.get(self.care,conv['id'])
        self.assertEqual(self.svc.list(self.owner,'permission'),[]);self.assertEqual(self.counts()['delivery_jobs'],before['delivery_jobs'])
        self.apply([current],owner_id='');self.assertEqual(self.current(lead)['owner'],'待分配');self.assertEqual(self.current(lead)['owner_id'],'')
    def test_retry_is_single_effect_even_after_later_changes_and_other_actor_cannot_reuse(self):
        lead=self.lead();request=self.body([lead],owner_id=self.care['id']);first=self.svc.leadops.apply(self.owner,request)
        self.apply([self.current(lead)],'tags',tags=['本周跟进'],tag_mode='add');before=self.counts();version=self.current(lead)['version']
        retry=self.svc.leadops.apply(self.owner,request);self.assertTrue(retry['replayed']);self.assertEqual(retry['versions'],first['versions'])
        self.assertEqual(self.current(lead)['version'],version);self.assertEqual(self.counts(),before)
        with self.assertRaisesRegex(ValueError,'不同内容'):self.svc.leadops.apply(self.owner,dict(request,owner_id=''))
        with self.assertRaises(PermissionError):self.svc.leadops.apply(self.ops,request)
    def test_concurrent_identical_requests_commit_one_effect(self):
        lead=self.lead();request=self.body([lead],owner_id=self.care['id'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:self.svc.leadops.apply(self.owner,request),range(2)))
        self.assertEqual(sorted(r['replayed'] for r in results),[False,True]);self.assertEqual(self.current(lead)['version'],2)
        self.assertEqual(self.counts()['lead_commands'],1);self.assertEqual(len(self.current(lead)['work_history']),1)
    def test_retry_rechecks_current_operator_scope(self):
        lead=self.lead();request=self.body([lead],owner_id=self.care['id']);self.svc.leadops.apply(self.ops,request)
        self.access(self.ops,accounts=[])
        with self.assertRaises(PermissionError):self.svc.leadops.apply(self.ops,request)
    def test_tag_normalisation_search_removal_and_sensitive_search_boundary(self):
        lead=self.lead();self.apply([lead],'tags',tags=[' ＡＢＣ ','ABC','本周跟进','联系13812345678'],tag_mode='add')
        current=self.current(lead);self.assertEqual(current['tags'],['ABC','本周跟进','联系13812345678'])
        self.assertEqual(self.svc.records.page(self.owner,'lead',query='ABC')['items'][0]['id'],lead['id'])
        self.assertEqual(self.svc.records.page(self.owner,'lead',query='本周跟进')['items'][0]['id'],lead['id'])
        self.assertEqual(self.svc.records.page(self.owner,'lead',query='13812345678')['items'],[])
        self.assertNotIn('13812345678',json.dumps(self.svc.public_response(self.owner,current),ensure_ascii=False))
        self.assertEqual(self.apply([current],'tags',tags=['ABC'],tag_mode='add')['changed'],0)
        self.apply([current],'tags',tags=['ＡＢＣ'],tag_mode='remove');self.assertNotIn('ABC',self.current(lead)['tags'])
    def test_all_final_tag_limits_prevalidated_and_control_characters_rejected(self):
        a=self.lead('甲');b=self.lead('乙',tags=[f'tag-{i}' for i in range(20)]);before=self.counts()
        with self.assertRaisesRegex(ValueError,'整批未执行'):self.apply([a,b],'tags',tags=['new'],tag_mode='add')
        self.assertEqual(self.counts(),before);self.assertNotIn('tags',self.current(a))
        for tags in ([''],['a\u200bb'],['a'*25],['t']*21,[123]):
            with self.subTest(tags=tags),self.assertRaises(ValueError):self.apply([a],'tags',tags=tags,tag_mode='add')
    def test_confirm_rules_tasks_dedup_and_first_confirmation_are_idempotent(self):
        self.rule();a=self.lead('甲');b=self.lead('乙');result=self.apply([a,b],'review',status='已确认')
        self.assertEqual(result['changed'],2);self.assertEqual(len(self.svc.list(self.owner,'task')),2);first=self.current(a)['confirmed_at']
        self.apply([self.current(a),self.current(b)],'review',status='已确认')
        self.assertEqual(len(self.svc.list(self.owner,'task')),2);self.assertEqual(self.current(a)['confirmed_at'],first)
        self.assertEqual(len(self.current(a)['review_history']),2);self.assertEqual(self.svc.list(self.owner,'conversation'),[])
    def test_second_lead_failure_rolls_back_rules_tasks_index_and_receipt(self):
        self.rule();leads=sorted([self.lead('甲'),self.lead('乙')],key=lambda r:r['id']);before=self.counts();put=self.store.put
        def fail(kind,data,account_id='',record_id=None,version=None,db=None):
            if kind=='lead' and record_id==leads[1]['id']:raise ValueError('synthetic second row failure')
            return put(kind,data,account_id,record_id,version,db)
        with patch.object(self.store,'put',side_effect=fail),self.assertRaisesRegex(ValueError,'synthetic'):self.apply(leads,'review',status='已确认')
        self.assertEqual(self.counts(),before);self.assertTrue(all(self.current(r)['status']=='待复核' for r in leads))
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT version FROM record_index WHERE record_id=?',(leads[0]['id'],)).fetchone()[0],1)
    def test_rule_task_failure_rolls_back_single_and_bulk_review(self):
        self.rule();a=self.lead();put=self.store.put
        def fail(kind,*args,**kw):
            if kind=='task':raise ValueError('synthetic rule failure')
            return put(kind,*args,**kw)
        before=self.counts()
        with patch.object(self.store,'put',side_effect=fail):
            with self.assertRaises(ValueError):self.apply([a],'review',status='已确认')
            with self.assertRaises(ValueError):self.svc.action(self.owner,'review',a['id'],{'status':'已确认','reason':'单条兼容入口'})
        self.assertEqual(self.counts(),before);self.assertEqual(self.current(a)['version'],1)
    def test_rescoring_preserves_human_assignment_tags_review_and_history(self):
        source=self.svc.save(self.owner,'source',{'account_id':self.a['id'],'author_name':'合成客户','source_type':'主动咨询记录','content_text':'我在上海想采购软件，请提供报价','occurred_at':now(),'collection_basis':'合成开发测试资料'})
        lead=self.svc.analyze(self.owner,source['id']);self.apply([lead],owner_id=self.care['id']);self.apply([self.current(lead)],'tags',tags=['本周跟进'],tag_mode='add')
        self.apply([self.current(lead)],'review',status='已排除');before=self.current(lead);after=self.svc.analyze(self.owner,source['id'])
        for key in ('owner','owner_id','owner_revision','tags','work_history','status','review','review_history'):self.assertEqual(after[key],before[key],key)
    def test_member_revocation_clears_only_ineligible_assignments_and_reenable_does_not_restore(self):
        both=self.member('both','客服',[self.a['id'],self.b['id']]);a=self.lead('甲');b=self.lead('乙',self.b['id']);self.apply([a,b],owner_id=both['id'])
        self.access(both,accounts=[self.a['id']]);self.assertEqual(self.current(a)['owner_id'],both['id']);self.assertEqual(self.current(b)['owner_id'],'')
        self.access(both,accounts=[self.a['id'],self.b['id']]);self.assertEqual(self.current(b)['owner_id'],'')
        self.access(both,active=False);self.assertEqual(self.current(a)['owner_id'],'')
        self.access(both,active=True,role='审计只读');self.assertEqual(self.current(a)['owner_id'],'')
    def test_restore_preserves_current_owner_and_unassign_and_invalidates_commands(self):
        a=self.lead('甲');b=self.lead('乙');self.apply([a,b],owner_id=self.care['id']);backup=self.store.backup()
        request=self.body([self.current(a)],owner_id=self.ops['id']);self.svc.leadops.apply(self.owner,request);self.apply([self.current(b)],owner_id='')
        revision=self.current(a)['owner_revision'];self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.current(a)['owner_id'],self.ops['id']);self.assertNotEqual(self.current(a)['owner_revision'],revision);self.assertEqual(self.current(b)['owner_id'],'')
        with self.assertRaisesRegex(ValueError,'恢复而失效'):self.svc.leadops.apply(self.owner,request)
        with self.store.connect() as db:self.assertEqual({r[0] for r in db.execute('SELECT status FROM lead_commands')},{'RESTORED'})
    def test_restore_keeps_tags_historical_but_never_guesses_legacy_owner(self):
        a=self.lead();self.apply([a],'tags',tags=['旧标签'],tag_mode='add');backup=self.store.backup();self.apply([self.current(a)],'tags',tags=['新标签'],tag_mode='add')
        self.svc.backups.restore(self.owner,backup,self.password);restored=self.current(a);self.assertEqual(restored['tags'],['旧标签']);self.assertNotIn('owner_id',restored)
        self.apply([restored],owner_id=self.care['id']);backup2=self.store.backup()
        # Simulate no current structured allocation; archived membership must not become a new grant.
        current=self.current(a);clean={k:v for k,v in current.items() if k not in ('owner_id','owner_revision')};self.store.put('lead',clean,a['account_id'],a['id'],current['version'])
        self.svc.backups.restore(self.owner,backup2,self.password);self.assertEqual(self.current(a)['owner_id'],'')
    def test_delete_one_batch_member_clears_entire_receipt_and_deletion_replays(self):
        a=self.lead('甲');b=self.lead('乙');request=self.body([a,b],owner_id=self.care['id']);self.svc.leadops.apply(self.owner,request);backup=self.store.backup()
        self.svc.action(self.owner,'delete',a['id']);self.assertEqual(self.counts()['lead_commands'],0);self.assertEqual(self.counts()['lead_command_items'],0)
        self.svc.backups.restore(self.owner,backup,self.password)
        with self.assertRaises(ValueError):self.current(a)
        self.assertEqual(self.counts()['lead_commands'],0);self.assertEqual(self.counts()['lead_command_items'],0)
    def test_typed_root_owner_ids_preserved_without_untrusted_nested_exemption(self):
        value='13812345678'+'a'*21;lead=dict(self.lead(),owner_id=value,owner_revision=value,vendor={'owner_id':'13812345678','owner_revision':'13812345678'})
        visible=public_record(lead);self.assertEqual(visible['owner_id'],value);self.assertEqual(visible['owner_revision'],value)
        self.assertNotIn('13812345678',json.dumps(visible['vendor']))
        arbitrary=public_record({'kind':'model_run','id':uid(),'owner_id':'13812345678'});self.assertNotIn('13812345678',arbitrary['owner_id'])
