import unittest
from unittest.mock import patch

from app.service import Service
from app.store import Store
from tests import test_scoring


class ScoreRegradeTests(unittest.TestCase):
    setUp = test_scoring.ScoringTests.setUp
    tearDown = test_scoring.ScoringTests.tearDown
    source = test_scoring.ScoringTests.source
    state = test_scoring.ScoringTests.state
    data = test_scoring.ScoringTests.data
    save = test_scoring.ScoringTests.save
    password = test_scoring.ScoringTests.password

    def publish_rule(self, regrade=False):
        self.save()
        return self.svc.scoring.publish(self.owner, self.data(reason='确认将规则用于当前账号的游戏线索', regrade_existing=regrade))

    def make_lead(self, text, account=None):
        source = self.source(account_id=account or self.a['id'], content_text=text)
        return source, self.svc.analyze(self.owner, source['id'])

    def set_analysis_enabled(self, enabled):
        grant = self.svc.systems.grant(self.a['id'], 'source.analyze')
        self.svc.systems.update(self.owner, {'account_id': self.a['id'], 'task': 'source.analyze',
                                             'version': grant['version'], 'enabled': enabled, 'password': self.password})

    def test_scoped_batch_survives_restart_and_preserves_human_and_model_evidence(self):
        first, _ = self.make_lead('三角洲今晚找护航，怎么收费？')
        model = {'summary': '帮朋友问价', 'evidence': '怎么收费', 'intent': '询价', 'risk_flags': ['归属待核'],
                 'is_author_own_need': False, 'model_version': 'fixture-model', 'model_run_id': 'fixture-run',
                 'analysis_mode': '远程AI提取 + 本地规则评分'}
        with patch('app.service.ai_extract', return_value=model):
            lead = self.svc.analyze(self.owner, first['id'], remote=True)
        self.svc.action(self.owner, 'review', lead['id'], {'status': '已确认', 'reason': '人工核对来源'})
        customer = self.svc.action(self.owner, 'to_customer', lead['id'])
        before = self.store.get(lead['id'])
        self.make_lead('三角洲今晚预约护航，问价格')
        _, outside = self.make_lead('另一账号的线索，想购买软件', self.b['id'])
        published = self.publish_rule(regrade=True)
        job_id = published['regrade']['id']
        self.assertEqual(self.svc.scoring.process_regrades(limit=1), 1)
        self.assertEqual(self.state()['regrade']['examined'], 1)
        self.set_analysis_enabled(False)
        self.assertEqual(self.state()['regrade']['status'], 'paused')
        self.assertEqual(self.svc.scoring.process_regrades(), 0)

        self.svc = Service(Store(self.tmp.name))
        self.assertEqual(self.state()['regrade']['id'], job_id)
        self.set_analysis_enabled(True)
        with patch('app.service.ai_extract') as remote:
            self.assertEqual(self.svc.scoring.process_regrades(limit=1), 1)
            remote.assert_not_called()
        done = self.state()['regrade']
        self.assertEqual((done['status'], done['examined'], done['updated']), ('complete', 2, 2))
        after = self.store.get(lead['id'])
        self.assertEqual(after['rule_revision'], published['active']['revision'])
        self.assertEqual(after['grade'], 'B')
        self.assertEqual(after['customer_id'], customer['id'])
        self.assertEqual(after['model_rule_revision'], before['rule_revision'])
        for field in ('status', 'review', 'review_history', 'owner', 'contact_status', 'evidence', 'model_run_id', 'risk_flags'):
            self.assertEqual(after[field], before[field], field)
        self.assertEqual(self.store.get(outside['id']), outside)
        self.assertEqual(self.svc.scoring.evaluations(self.owner, lead['id'])['items'][0]['refresh_reason'], '批量重评')
        self.assertEqual(self.svc.scoring.start_regrade(self.owner, self.data())['regrade'], done)
        self.assertEqual(self.svc.scoring.process_regrades(), 0)

    def test_page_failure_rolls_back_and_retry_resumes_committed_checkpoint(self):
        leads = [self.make_lead(f'三角洲护航怎么收费第{i}条')[1] for i in range(3)]
        leads.sort(key=lambda lead: lead['id'])
        queued = self.publish_rule(regrade=True)['regrade']
        self.assertEqual(self.svc.scoring.process_regrades(limit=1), 1)
        committed = self.store.get(leads[0]['id'])
        original = self.svc._save_lead_score

        def fail_last(db, user, source, result, old, effect_key=None):
            saved = original(db, user, source, result, old, effect_key)
            if old['id'] == leads[-1]['id']:
                raise RuntimeError('synthetic interruption after a write')
            return saved

        with patch.object(self.svc, '_save_lead_score', side_effect=fail_last):
            self.assertEqual(self.svc.scoring.process_regrades(limit=2), 0)
        failure = self.state()['regrade']
        self.assertEqual((failure['status'], failure['examined'], failure['updated']), ('failed', 1, 1))
        for old in leads[1:]:
            self.assertEqual(self.store.get(old['id']), old)
            self.assertEqual(len(self.svc.scoring.evaluations(self.owner, old['id'])['items']), 1)
        retry = self.svc.scoring.start_regrade(self.owner, self.data())['regrade']
        self.assertEqual(retry['id'], queued['id'])
        self.assertEqual(self.svc.scoring.process_regrades(limit=2), 2)
        self.assertEqual(self.store.get(committed['id']), committed)
        self.assertEqual(self.state()['regrade']['updated'], 3)

    def test_publish_without_job_supersedes_pending_work_and_restore_discards_jobs(self):
        _, lead = self.make_lead('三角洲护航今天价格')
        queued = self.publish_rule(regrade=True)
        backup = self.store.backup()
        self.save()
        with self.assertRaisesRegex(ValueError, '布尔'):
            self.svc.scoring.publish(self.owner, self.data(reason='检查重评参数不能被字符串意外触发', regrade_existing='false'))
        self.assertEqual(self.state()['regrade']['id'], queued['regrade']['id'])
        active = self.publish_rule()
        self.assertEqual(active['regrade']['status'], 'superseded')
        self.assertEqual(self.svc.scoring.process_regrades(), 0)
        self.svc.backups.restore(self.owner, backup, self.password)
        self.assertIsNone(self.state()['regrade'])
        self.assertEqual(self.state()['active'], active['active'])
        self.assertEqual(self.store.get(lead['id'])['rule_revision'], lead['rule_revision'])


if __name__ == '__main__':
    unittest.main()
