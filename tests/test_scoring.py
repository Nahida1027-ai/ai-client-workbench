import json
import sqlite3
from contextlib import closing
from pathlib import Path
import unittest
from unittest.mock import patch
from app.store import Store, SCHEMA_VERSION
from app.service import Service
from app.scoring import decoded,encoded
from app.scoring_rules import presets
from tests import test_workflows


class ScoringTests(unittest.TestCase):
    setUp=test_workflows.WorkflowTests.setUp
    tearDown=test_workflows.WorkflowTests.tearDown
    source=test_workflows.WorkflowTests.source
    password='test-password-123'
    def state(self,account=None):return self.svc.scoring.state(self.owner,account or self.a['id'])
    def data(self,account=None,**kw):
        account=account or self.a['id']
        return dict({'account_id':account,'version':self.state(account)['version'],'reauth_password':self.password},**kw)
    def save(self,name='私有规则',account=None):
        return self.svc.scoring.save(self.owner,self.data(account,config=dict(presets()[1]['config'],name=name)))
    def publish(self,name='发布规则',account=None):
        self.save(name,account)
        return self.svc.scoring.publish(self.owner,self.data(account,reason='已经核对规则，供本账号后续分析使用'))
    def operator(self,role='运营'):
        return self.svc.create_user({'name':'member-'+role,'password':self.password,'role':role,'accounts':[self.a['id']]},self.owner)
    def counts(self):
        with self.store.connect() as db:
            return tuple(db.execute('SELECT count(*) FROM '+name).fetchone()[0] for name in ('records','score_profiles','score_revisions','score_evaluations','audit','events'))
    def test_draft_does_not_activate_publish_is_immutable_and_restore_is_draft(self):
        initial=self.state();self.assertIsNone(initial['active']);self.assertIsNone(initial['draft'])
        self.assertEqual(self.svc.scoring.snapshot(self.a['id'])['engine'],'legacy-1.0')
        draft=self.save();self.assertIsNone(draft['active']);self.assertNotEqual(draft['version'],initial['version'])
        v1=self.svc.scoring.publish(self.owner,self.data(reason='已检查第一版业务规则并确认使用'))
        self.assertIsNone(v1['draft']);self.assertEqual(v1['active']['number'],1)
        self.assertEqual(self.state(self.b['id'])['active'],None)
        v2=self.publish('第二版')
        result=self.svc.scoring.restore(self.owner,self.data(revision=v1['active']['revision'],reason='检查历史配置并恢复为待审草稿'))
        self.assertEqual(result['active'],v2['active']);self.assertEqual(result['draft'],v1['active']['config'])
        v3=self.svc.scoring.publish(self.owner,self.data(reason='已完成回退检查，重新发布第一版内容'))
        self.assertEqual(v3['active']['number'],3);self.assertNotEqual(v3['active']['revision'],v1['active']['revision'])
        page=self.svc.scoring.revisions(self.owner,self.a['id'],limit=2)
        self.assertEqual([r['number'] for r in page['items']],[3,2]);self.assertEqual(page['next_before'],2)
        tail=self.svc.scoring.revisions(self.owner,self.a['id'],before=2,limit=2)
        self.assertEqual(tail['items'],[v1['active']]);self.assertIsNone(tail['next_before'])
        self.assertEqual(self.svc.scoring.revisions(self.owner,self.b['id'])['items'],[])
    def test_mutations_recheck_password_version_scope_and_publish_reason(self):
        stale=self.data(config={'name':'过期页面'});self.save()
        with self.assertRaisesRegex(ValueError,'已改变'):self.svc.scoring.save(self.owner,stale)
        before=self.counts()
        for data in [self.data(reason='短'),self.data(reason='足够长的理由但是错误的密码',reauth_password='bad')]:
            with self.assertRaises((ValueError,PermissionError)):self.svc.scoring.publish(self.owner,data)
        with self.assertRaises(ValueError):self.svc.scoring.publish(self.owner,self.data(self.b['id'],reason='本账号没有保存过任何规则草稿'))
        with self.assertRaises(ValueError):self.svc.scoring.restore(self.owner,self.data(revision='missing',reason='测试不存在的历史版本不可恢复'))
        after=self.counts();self.assertEqual(after[:4]+after[5:],before[:4]+before[5:])
        self.assertEqual(after[4],before[4]+1)  # The failed password is intentionally audited.
        for account in ([],True,123,None,'a'*129):
            with self.subTest(account=account),self.assertRaises(ValueError):self.svc.scoring.state(self.owner,account)
        for revision in ([],True,123,None,'a'*129):
            with self.subTest(revision=revision),self.assertRaises(ValueError):
                self.svc.scoring.restore(self.owner,self.data(revision=revision,reason='测试无效的评分版本输入格式'))
    def test_roles_and_fresh_member_revocation_apply_to_all_scoring_reads(self):
        operator=self.operator();self.save()
        self.assertIsNotNone(self.svc.scoring.state(operator,self.a['id'])['draft'])
        with self.assertRaises(PermissionError):self.svc.scoring.save(operator,self.data(config={'name':'越权'}))
        with self.assertRaises(PermissionError):self.svc.scoring.state(operator,self.b['id'])
        for role in ('客服','知识管理员','审计只读'):
            with self.assertRaises(PermissionError):self.svc.scoring.state(self.operator(role),self.a['id'])
        with self.store.connect() as db:db.execute('UPDATE users SET accounts=? WHERE id=?',('[]',operator['id']))
        for call in (lambda:self.svc.scoring.state(operator,self.a['id']),lambda:self.svc.scoring.revisions(operator,self.a['id'])):
            with self.assertRaises(PermissionError):call()
    def test_preview_masks_contact_and_cannot_create_records_or_permissions(self):
        operator=self.operator();before=self.counts()
        data={'account_id':self.a['id'],'config':presets()[1]['config'],'source':{'content_text':'三角洲护航多少钱，13812345678 或 alice@example.test','source_type':'主动咨询记录'}}
        result=self.svc.scoring.preview(operator,data)
        self.assertTrue(result['preview']);self.assertEqual(result['contact_status'],'UNKNOWN')
        self.assertNotIn('13812345678',json.dumps(result));self.assertNotIn('alice@example.test',json.dumps(result))
        self.assertEqual(self.counts(),before)
        with self.assertRaises(ValueError):self.svc.scoring.preview(operator,dict(data,source=dict(data['source'],author_id='unneeded')))
        with self.assertRaises(ValueError):self.svc.scoring.preview(operator,dict(data,source=dict(data['source'],source_type='invalid')))
        with self.assertRaises(ValueError):self.svc.scoring.preview(operator,dict(data,source=dict(data['source'],occurred_at='2026-11-10T01:00:00')))
    def test_new_scoring_keeps_review_crm_and_full_history_beyond_inline_limit(self):
        source=self.source(content_text='三角洲今晚找护航，怎么收费？');legacy=self.svc.analyze(self.owner,source['id'])
        self.assertEqual(legacy['engine_version'],'legacy-1.0')
        self.svc.action(self.owner,'review',legacy['id'],{'status':'已确认','reason':'人工已核实具体需求'})
        customer=self.svc.action(self.owner,'to_customer',legacy['id']);old=self.store.get(legacy['id'])
        published=self.publish()
        for _ in range(22):lead=self.svc.analyze(self.owner,source['id'])
        self.assertEqual(lead['rule_revision'],published['active']['revision']);self.assertEqual(lead['grade'],'A')
        self.assertEqual(lead['status'],'已确认');self.assertEqual(lead['customer_id'],customer['id'])
        for field in ('review','review_history','confirmed_at','owner'):self.assertEqual(lead[field],old[field])
        self.assertEqual(lead['contact_status'],'UNKNOWN');self.assertEqual(len(lead['score_history']),20)
        page=self.svc.scoring.evaluations(self.owner,lead['id'],limit=10);items=page['items']
        while page['next_before'] is not None:
            page=self.svc.scoring.evaluations(self.owner,lead['id'],before=page['next_before'],limit=10);items+=page['items']
        self.assertEqual(len(items),23);self.assertEqual(len({r['id'] for r in items}),23)
        self.assertEqual(items[0]['source_version'],source['version']);self.assertEqual(items[0]['review_label'],'人工已核实具体需求')
        self.assertEqual(items[-1]['policy_snapshot']['name'],'软件');self.assertEqual(items[-1]['review_status'],'待复核')
        self.assertEqual(self.svc.list(self.owner,'permission'),[]);self.assertEqual(self.svc.list(self.owner,'delivery'),[])
    def test_sensitive_policy_and_evaluations_are_encrypted_at_rest(self):
        marker='PRIVATE_SCORING_明确业务词';self.publish(marker);self.save('PRIVATE_DRAFT_未发布规则')
        source=self.source(content_text=marker+'，想找护航怎么收费');lead=self.svc.analyze(self.owner,source['id'])
        with self.store.connect() as db:
            for table,column in [('score_profiles','draft'),('score_revisions','payload'),('score_evaluations','payload')]:
                cipher=db.execute('SELECT '+column+' FROM '+table).fetchone()[0]
                self.assertNotIn('PRIVATE_',cipher);self.assertIn('PRIVATE_',json.dumps(decoded(cipher),ensure_ascii=False))
        self.assertNotIn(marker.encode(),Path(self.store.path).read_bytes())
        member=self.operator();self.assertTrue(self.svc.scoring.evaluations(member,lead['id'])['items'])
        with self.store.connect() as db:db.execute('UPDATE users SET accounts=? WHERE id=?',('[]',member['id']))
        with self.assertRaises(PermissionError):self.svc.scoring.evaluations(member,lead['id'])
    def test_inflight_policy_source_and_role_changes_discard_remote_result(self):
        for mutation in ('policy','source','role'):
            with self.subTest(mutation=mutation):
                source=self.source(content_text='三角洲今晚护航多少钱 '+mutation);user=self.owner if mutation!='role' else self.operator()
                def response(*args):
                    if mutation=='policy':self.publish('新的生效配置')
                    elif mutation=='source':self.svc.save(self.owner,'source',dict(source,content_text='修订正文'),source['id'],source['version'])
                    else:
                        with self.store.connect() as db:db.execute("UPDATE users SET role='客服' WHERE id=?",(user['id'],))
                    return {'is_author_own_need':True,'risk_flags':[]}
                with patch('app.service.ai_extract',side_effect=response),self.assertRaises((ValueError,PermissionError)):
                    self.svc.analyze(user,source['id'],True)
                with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM score_evaluations WHERE source_id=?',(source['id'],)).fetchone()[0],0)
                self.assertFalse(any(r.get('source_id')==source['id'] for r in self.svc.list(self.owner,'lead')))
    def test_scoring_and_publish_roll_back_with_audit_failure(self):
        source=self.source();before=self.counts()
        with patch.object(self.store,'log',side_effect=RuntimeError('audit failed')),self.assertRaises(RuntimeError):self.svc.analyze(self.owner,source['id'])
        self.assertEqual(self.counts(),before)
        state=self.save();before=self.counts()
        with patch.object(self.store,'log',side_effect=RuntimeError('audit failed')),self.assertRaises(RuntimeError):
            self.svc.scoring.publish(self.owner,self.data(reason='模拟审计故障时不得部分发布'))
        self.assertEqual(self.counts(),before);self.assertEqual(self.state(),state)
    def test_restore_preserves_current_policy_and_draft_and_deletion_ledger(self):
        v1=self.publish('原先版本');source=self.source();lead=self.svc.analyze(self.owner,source['id']);backup=self.store.backup()
        v2=self.publish('恢复前的新版本');draft=self.save('恢复前未发布的草稿')
        self.svc.backups.restore(self.owner,backup,self.password)
        restored=self.state();self.assertEqual(restored['active'],v2['active']);self.assertEqual(restored['draft'],draft['draft'])
        self.assertNotEqual(restored['version'],draft['version'])
        self.assertEqual(len(self.svc.scoring.revisions(self.owner,self.a['id'])['items']),2)
        self.assertEqual(self.svc.scoring.evaluations(self.owner,lead['id'])['items'][0]['rule_revision'],v1['active']['revision'])
        self.svc.action(self.owner,'delete',source['id'])
        self.svc.backups.restore(self.owner,backup,self.password)
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM score_evaluations').fetchone()[0],0)
    def test_schema12_upgrade_is_idempotent_and_preserves_records(self):
        source=self.source()
        with self.store.connect() as db:
            for table in ('score_profiles','score_revisions','score_evaluations','score_regrade_jobs'):db.execute('DROP TABLE '+table)
            db.execute('PRAGMA user_version=12')
        upgraded=Store(self.tmp.name);Service(upgraded)
        Service(Store(self.tmp.name))
        self.assertEqual(upgraded.get(source['id'])['content_text'],source['content_text'])
        with upgraded.connect() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],SCHEMA_VERSION)
            self.assertEqual(db.execute('SELECT count(*) FROM score_revisions').fetchone()[0],0)
    def test_restore_schema12_backup_keeps_current_rules_without_inventing_history(self):
        source=self.source();backup=self.store.backup()
        with closing(sqlite3.connect(self.store.directory/'backups'/backup)) as db,db:
            for table in ('score_profiles','score_revisions','score_evaluations','score_regrade_jobs'):db.execute('DROP TABLE '+table)
            db.execute('PRAGMA user_version=12')
        state=self.publish('升级后发布的规则')
        self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.state()['active'],state['active']);self.assertEqual(self.store.get(source['id'])['id'],source['id'])
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM score_evaluations').fetchone()[0],0)
    def test_restore_rejects_corrupt_historical_rules_and_cross_account_evaluations(self):
        v1=self.publish();source=self.source();self.svc.analyze(self.owner,source['id'])
        backup=self.store.backup();self.publish('现行规则');state=self.state()
        file=self.store.directory/'backups'/backup
        with closing(sqlite3.connect(file)) as db,db:
            value=dict(v1['active'],config=dict(v1['active']['config'],name='损坏的历史版本'))
            db.execute('UPDATE score_revisions SET payload=?',(encoded(value),))
        with self.assertRaisesRegex(ValueError,'校验失败'):self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.state(),state)
        with closing(sqlite3.connect(file)) as db,db:
            db.execute('UPDATE score_revisions SET payload=?',(encoded(v1['active']),))
            db.execute('UPDATE score_evaluations SET account_id=?',(self.b['id'],))
        with self.assertRaisesRegex(ValueError,'关联无效'):self.svc.backups.restore(self.owner,backup,self.password)
        self.assertEqual(self.state(),state)
    def test_remote_history_uses_actual_model_identity_and_original_policy_snapshot(self):
        self.publish();source=self.source(content_text='三角洲今晚找护航，怎么收费？')
        self.store.setting('model',{'enabled':True,'url':'https://models.example.invalid/chat','name':'actual-test-model','daily_limit':10})
        output={'summary':'询问护航价格','evidence_quote':'怎么收费','is_author_own_need':True,'risk_flags':[],
                '_model_version':'spoofed','_model_run_id':'spoofed'}
        with patch('app.analysis.remote_json',return_value={'choices':[{'message':{'content':json.dumps(output)}}]}) as remote:
            lead=self.svc.analyze(self.owner,source['id'],True)
        self.assertEqual(remote.call_count,1);self.assertEqual(lead['model_version'],'actual-test-model')
        self.assertNotEqual(lead['model_run_id'],'spoofed')
        history=self.svc.scoring.evaluations(self.owner,lead['id'])['items'][0]
        self.assertEqual(history['model_version'],'actual-test-model');self.assertEqual(history['model_run_id'],lead['model_run_id'])
        self.assertEqual(history['evidence'],'怎么收费');self.assertEqual(history['source_version'],source['version'])
    def test_historical_revision_integrity_and_paging_validation(self):
        state=self.publish();revision=state['active']['revision']
        for before,limit in [(-1,2),(True,1),(0,0),(0,101),(0,True)]:
            with self.assertRaises(ValueError):self.svc.scoring.revisions(self.owner,self.a['id'],before,limit)
        with self.store.connect() as db:
            value=dict(state['active'],config=dict(state['active']['config'],name='被篡改'))
            db.execute('UPDATE score_revisions SET payload=? WHERE revision=?',(encoded(value),revision))
        with self.assertRaisesRegex(ValueError,'校验失败'):self.state()


if __name__=='__main__':unittest.main()
