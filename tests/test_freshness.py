import datetime as dt
import unittest
from unittest.mock import patch

from app.freshness import STATE_KEY, refresh_daily
from app.scoring_rules import evaluate
from app.server import worker_cycle
from app.service import Service
from app.store import Store
from tests import test_scoring


class DailyFreshnessTests(unittest.TestCase):
    setUp = test_scoring.ScoringTests.setUp
    tearDown = test_scoring.ScoringTests.tearDown
    source = test_scoring.ScoringTests.source
    state = test_scoring.ScoringTests.state
    data = test_scoring.ScoringTests.data
    save = test_scoring.ScoringTests.save
    publish = test_scoring.ScoringTests.publish
    password = test_scoring.ScoringTests.password

    def make_lead(self, account=None, text='三角洲今晚找护航，怎么收费？'):
        stamp = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        account = account or self.a['id']
        source = self.source(account_id=account, occurred_at=stamp.isoformat(), content_text=text)
        lead = self.svc.analyze(self.owner, source['id'])
        self.assertEqual(lead['components']['T'], 10)
        return source, lead, stamp

    def test_time_update_preserves_evidence_model_rule_and_crm(self):
        original = self.publish('原始规则')
        source, _, stamp = self.make_lead()
        model = {'summary': '需求摘要', 'evidence': '怎么收费', 'intent': '询价', 'risk_flags': ['归属待核'],
                 'is_author_own_need': False, 'model_version': 'fixture-model', 'model_run_id': 'fixture-run',
                 'analysis_mode': '远程AI提取 + 本地规则评分'}
        with patch('app.service.ai_extract', return_value=model):
            lead = self.svc.analyze(self.owner, source['id'], remote=True)
        self.svc.action(self.owner, 'review', lead['id'], {'status': '已确认', 'reason': '人工核实需求'})
        customer = self.svc.action(self.owner, 'to_customer', lead['id'])
        before = self.store.get(lead['id'])
        self.publish('已发布的新规则')
        at = stamp + dt.timedelta(days=2)
        with patch('app.service.ai_extract') as remote:
            self.assertEqual(refresh_daily(self.svc, at), 1)
            remote.assert_not_called()
        after = self.store.get(lead['id'])
        self.assertEqual(after['components'], dict(before['components'], T=7))
        self.assertEqual(after['score'], before['score'] - 3)
        self.assertEqual(after['grade'], 'B')
        self.assertEqual(after['customer_id'], customer['id'])
        for field in ('evidence', 'summary', 'status', 'review', 'confirmed_at', 'review_history',
                      'model_version', 'model_run_id', 'contact_status', 'source_version', 'policy_sha256'):
            self.assertEqual(after[field], before[field], field)
        history = self.svc.scoring.evaluations(self.owner, lead['id'])['items'][0]
        self.assertEqual(history['rule_revision'], original['active']['revision'])
        self.assertEqual(history['refresh_reason'], '每日新鲜度更新')
        self.assertEqual(history['review_status'], '已确认')
        self.assertEqual(refresh_daily(self.svc, at + dt.timedelta(minutes=1)), 0)
        self.assertEqual(self.store.get(lead['id'])['version'], after['version'])

    def test_progress_survives_restart_and_respects_task_grant_and_source_versions(self):
        _, allowed, stamp = self.make_lead(text='需要软件一')
        _, denied, _ = self.make_lead(self.b['id'], text='需要软件二')
        source, edited, _ = self.make_lead(text='需要软件三')
        self.svc.systems.update(self.owner, {'account_id': self.b['id'], 'task': 'source.analyze',
                                             'version': 'initial', 'enabled': False, 'password': self.password})
        # Simulate a mismatched historical version at the storage boundary.
        # The public save method correctly treats existing source text as immutable.
        self.store.put('source', dict(source, content_text='已修订正文'), source['account_id'], source['id'], source['version'])
        at = stamp + dt.timedelta(days=2)
        changes = refresh_daily(self.svc, at, limit=1)
        self.assertFalse(self.store.setting(STATE_KEY)['complete'])
        restarted = Service(Store(self.tmp.name))
        for _ in range(2):
            changes += refresh_daily(restarted, at, limit=1)
        self.assertEqual(changes, 1)
        self.assertTrue(self.store.setting(STATE_KEY)['complete'])
        self.assertEqual(self.store.get(allowed['id'])['components']['T'], 7)
        self.assertEqual(self.store.get(denied['id'])['version'], denied['version'])
        self.assertEqual(self.store.get(edited['id'])['version'], edited['version'])

    def test_audit_failure_rolls_back_progress_and_restore_rechecks_time(self):
        _, lead, stamp = self.make_lead()
        backup = self.store.backup()
        at = stamp + dt.timedelta(days=8)
        with patch.object(self.store, 'log', side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                refresh_daily(self.svc, at)
        self.assertEqual(self.store.setting(STATE_KEY), {})
        self.assertEqual(self.store.get(lead['id'])['version'], lead['version'])
        self.assertEqual(len(self.svc.scoring.evaluations(self.owner, lead['id'])['items']), 1)
        self.assertEqual(refresh_daily(self.svc, at), 1)
        self.svc.backups.restore(self.owner, backup, self.password)
        self.assertEqual(self.store.setting(STATE_KEY), {})
        self.assertEqual(refresh_daily(self.svc, at), 1)
        self.assertEqual(self.store.get(lead['id'])['components']['T'], 3)

    def test_normal_worker_updates_persisted_score_from_an_earlier_day(self):
        self.publish()
        stamp = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
        source = self.source(occurred_at=stamp.isoformat(), content_text='三角洲今晚找护航，怎么收费？')
        self.svc.events.process()
        lead, = self.store.list('lead')
        past = stamp + dt.timedelta(hours=1)
        prior = evaluate(source, lead['policy_snapshot'], at=past)
        old = dict(lead, **{key: prior[key] for key in ('score', 'grade', 'components')}, evaluated_at=past.isoformat())
        self.store.put('lead', old, lead['account_id'], lead['id'], lead['version'])
        self.assertEqual(prior['components']['T'], 10)
        worker_cycle(self.svc)
        after = self.store.get(lead['id'])
        self.assertEqual(after['components']['T'], 7)
        self.assertEqual(after['refresh_reason'], '每日新鲜度更新')
        self.assertEqual(after['rule_revision'], old['rule_revision'])


if __name__ == '__main__':
    unittest.main()
