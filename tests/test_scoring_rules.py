import datetime as dt
import unittest
from app.scoring_rules import evaluate,normalize_policy,presets


class ScoringRuleTests(unittest.TestCase):
    def setUp(self):
        self.config=presets()[1]['config'];self.at=dt.datetime(2026,11,10,12,tzinfo=dt.timezone.utc)
    def score(self,text,**kw):
        return evaluate(dict(content_text=text,source_type='主动咨询记录',occurred_at=self.at.isoformat(),**kw),self.config,self.at)
    def test_domain_examples_separate_inquiry_social_support_peer_and_refusal(self):
        examples={
            '三角洲今晚想找护航，怎么收费？':'inquiry',
            '有没有护航？我还没想好时间':'inquiry',
            '有没有人周末一起玩？':'social',
            '我做护航，欢迎找我':'peer',
            '上次体验有问题，要反馈一下':'support',
            '不找护航，别再联系了':'rejected',
            '今天三角洲的画面真不错':'discussion',
            '怎么调整游戏画面？':'question'}
        for text,category in examples.items():
            with self.subTest(text=text):
                value=self.score(text);self.assertEqual(value['intent_category'],category)
                self.assertEqual(value['contact_status'],'UNKNOWN')
                if category not in ('inquiry','question'):self.assertEqual(value['score'],0);self.assertFalse(value['inquiry'])
    def test_grade_needs_commercial_evidence_and_is_independent_of_contact(self):
        value=self.score('三角洲今晚想找护航，怎么收费？')
        self.assertEqual(value['components'],dict(D=30,I=18,F=18,T=10,B=10,N=0))
        self.assertEqual(value['score'],86);self.assertEqual(value['grade'],'A');self.assertEqual(value['contact_status'],'UNKNOWN')
        value=self.score('三角洲今晚找护航')
        self.assertGreaterEqual(value['score'],75);self.assertEqual(value['grade'],'B')
        self.assertIn('commercial_intent',value['missing_fields'])
        self.assertLess(self.score('朋友说三角洲今晚想找护航，怎么收费？')['score'],86)
    def test_fixed_refusal_and_exclusions_cannot_be_promoted_by_price(self):
        self.config['reject_terms']=[];self.config['exclude_words']=['仅限招聘']
        for text,category in [('护航多少钱？不要联系','rejected'),('不需要，三角洲预约护航','rejected'),('仅限招聘，护航多少钱','excluded')]:
            value=self.score(text);self.assertEqual(value['score'],0);self.assertEqual(value['intent_category'],category)
    def test_time_boundaries_missing_future_and_noninbound_behavior(self):
        source={'content_text':'护航怎么收费','source_type':'公开内容人工记录'}
        for age,points in [(0,10),(1,10),(1.01,7),(7,7),(7.01,3),(30,3),(30.01,0),(-.01,0)]:
            value=evaluate(dict(source,occurred_at=(self.at-dt.timedelta(days=age)).isoformat()),self.config,self.at)
            self.assertEqual(value['components']['T'],points);self.assertEqual(value['components']['B'],0)
        for stamp in ('','invalid','2026-11-10T12:00:00',None):
            value=evaluate(dict(source,occurred_at=stamp),self.config,self.at)
            self.assertEqual(value['components']['T'],0);self.assertIn('occurred_at',value['missing_fields'])
        with self.assertRaises(ValueError):evaluate(source,self.config,dt.datetime(2026,11,10))
    def test_unicode_matching_has_exact_original_character_spans(self):
        self.config.update(keywords=['ABC','strasse','é','가','ffi','😀'],need_terms=['多少钱'],price_terms=['多少钱'])
        text='😀 ＡＢＣ StraßE e\u0301 가 ﬃ，多少钱？'
        value=self.score(text);self.assertEqual(set(value['matched_terms']),set(self.config['keywords']))
        for signal in value['signals']:
            self.assertEqual(signal['quote'],text[signal['start']:signal['end']])
        self.assertIn('e\u0301',[s['quote'] for s in value['signals']]);self.assertIn('StraßE',[s['quote'] for s in value['signals']])
    def test_terms_are_literal_and_normalized_without_aliasing(self):
        value=normalize_policy({'name':'  Ａ  ','keywords':['ＡＢＣ','abc','护航']})
        self.assertEqual(value['name'],'A');self.assertEqual(value['keywords'],['ABC','护航'])
        self.config.update(keywords=['.*','(a+)+$'],need_terms=['?'])
        self.assertEqual(self.score('abc多少钱')['matched_terms'],[])
        self.assertIn('.*',self.score('.*?')['matched_terms'])
        first=presets();first[0]['config']['keywords'].append('修改');self.assertNotIn('修改',presets()[0]['config']['keywords'])
    def test_validation_rejects_unknown_fields_types_controls_and_oversize(self):
        invalid=[{},[],{'name':'x','unknown':1},{'name':1},{'name':'x','keywords':'x'},
                 {'name':'x','keywords':['']},{'name':'x','keywords':[1]},{'name':'x','keywords':['a']*51},
                 {'name':'x','keywords':['a'*61]},{'name':'x'*81},{'name':'x\u202e'},
                 {'name':'x','description':'x\x00'}]
        for value in invalid:
            with self.subTest(value=value),self.assertRaises(ValueError):normalize_policy(value)
        self.assertEqual(normalize_policy({'name':'x','description':'甲\n乙'})['description'],'甲\n乙')
        for text in ('','  ','a'*30001,None):
            with self.assertRaises(ValueError):self.score(text)


if __name__=='__main__':unittest.main()
