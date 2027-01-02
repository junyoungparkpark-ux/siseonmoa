import datetime as dt
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import json
import tempfile
from pathlib import Path
from contextlib import chdir
from urllib.error import HTTPError

import poll_watch as watch
import poll_support as support
import poll_sync as sync
from test_poll_sync import ROW, DETAIL, NOW


class SourceTests(unittest.TestCase):
    def test_render_only_missing_page_and_keep_original_when_unhelpful(self):
        with patch.object(support, 'rendered',return_value='cup') as browser:
            def fetch(url):
                return b'hello'
            self.assertEqual(support.readable(fetch,'site',lambda s:'hello' in s),'hello')
            browser.assert_not_called()
            self.assertEqual(support.readable(fetch,'site',lambda s:'cup' in s),'cup')
            self.assertEqual(support.readable(fetch,'site',lambda s:'x' in s),'hello')
            def forbidden(url):
                raise HTTPError(url,403,'blocked',{},None)
            with self.assertRaises(HTTPError):
                support.readable(forbidden,'site',lambda s:False)
            self.assertEqual(browser.call_count,2)

    def test_host_and_method_isolation(self):
        base='https://www.nesdc.go.kr/portal/list.do'
        req=SimpleNamespace(url=base,method='GET',resource_type='document')
        self.assertTrue(support.allowed_request(req,base))
        for url in ['https://www.nesdc.go.kr.example.org/', 'https://view.asiae.co.kr/',
                    'http://www.nesdc.go.kr/', 'https://user@www.nesdc.go.kr/']:
            req.url=url
            self.assertFalse(support.allowed_request(req,base))
        req.url,req.method=base,'POST'
        self.assertFalse(support.allowed_request(req,base))

    def test_rendered_registry(self):
        cells=''.join(f'<span class="col">{s}</span>' for s in ROW[1:])
        body=f'<a class="tr row" href="?nttId={ROW[0]}">{cells}</a>'
        with patch.object(sync,'get',return_value=b'<script></script>'), \
             patch.object(support,'rendered',side_effect=[body,body,body.replace('19684','10000').replace('2026-12-19','2026-10-05')]):
            self.assertEqual(list(sync.scan(NOW,7)),[ROW])

    def test_desk_link_origin(self):
        sync.desk_links.cache_clear()
        self.addCleanup(sync.desk_links.cache_clear)
        body='<a href="/news/1">국정 지지율 여론조사꽃</a><a href="https://example.com/2">ARS 대통령</a>'
        with patch.object(sync,'get',return_value=body.encode()):
            self.assertEqual(sync.desk_links('flower-ars','여론조사꽃'),['https://www.mindlenews.com/news/1'])

    def test_partial_table_completion(self):
        old=dict(sample=5,ages=[[2,20,None],[3]],ageLabels=['a','b'])
        group={'ages':[['a',2,20,70],['b',3,21,68]]}
        self.assertEqual(support.merge_groups(old,group)['ages'],[[2,20,70],[3,21,68]])
        self.assertFalse(support.merge_groups(dict(old,ageLabels=['b','a']),group))
        with self.assertRaisesRegex(ValueError,'partial breakdown'):
            support.merge_groups(dict(old,ages=[[2,21,None],[3]]),group)

    def test_scan_never_publishes_alone(self):
        info=sync.metadata(ROW,sync.Page(DETAIL))
        old=dict(id='flower-ars',agency='여론조사꽃',client='여론조사꽃 자체조사',method='무선 ARS 100% RDD',
                 population='전국 만 18세 이상',regNo=17405,register=19668,release='2026-12-14',to='2026-12-12',trend=[])
        data=dict(revision=7,records=[old])
        levels=(30,68,2)
        with patch.object(sync,'sample_groups',return_value={}), \
             patch.object(sync,'read_table',return_value=(levels,[1,2],{'ages':[['a',1005,20,80]]})), \
             patch.object(sync,'early_result',side_effect=[None,((31,67,2),'https://example.org'),(levels,'https://example.org')]):
            def run():
                return sync.sync_record(ROW,sync.Page(DETAIL),info,sync.ScannedTable('scan'),data,NOW,old)
            for _ in range(2):
                with self.assertRaisesRegex(ValueError,'unconfirmed OCR'):
                    run()
                self.assertEqual(data['revision'],7)
            self.assertEqual(run(),'national-only')
            self.assertFalse(data['records'][0]['questions'])
            self.assertFalse(data['records'][0]['ages'])

    def test_unavailable_source_does_not_stop_others(self):
        other=('19683','17417',*ROW[2:])
        with tempfile.TemporaryDirectory() as d, chdir(d), \
             patch.object(sync,'restricted',return_value=False),patch.object(sync,'scan',return_value=[other,ROW]), \
             patch.object(sync,'weekly_candidates',return_value=[]),patch.object(sync,'get',side_effect=[OSError(), DETAIL.encode()]), \
             patch.object(support,'rendered',return_value=None):
            sync.POLL_FILE.write_text('{"revision":3,"records":[]}')
            sync.main()
            q=json.loads(Path('poll-review.json').read_text())
            self.assertEqual(q['17417']['status'],'check-source')
            self.assertEqual(q['17418']['status'],'check-release')
            self.assertIn('national',q['17418']['missing'])


class WatchTests(unittest.TestCase):
    def test_check_uses_actual_records_and_registration(self):
        review={'99':dict(status='verified current record',register=67)}
        polls=dict(records=[],separatePolls=[dict(id='weekly',agency='리얼미터',release='2026-12-21',
                          questions=[],relatedSurveys=[dict(regNo=99,register=67,questions=[['정당']])])])
        report,alerts=watch.check_rows(polls,review,NOW)
        self.assertFalse(alerts)
        self.assertEqual(report[0][2],'수록')
        review['99']['register']=68
        self.assertTrue(watch.check_rows(polls,review,NOW)[1])

    def test_waiting_vs_delayed(self):
        entry=dict(status='check-release',register=2,scheduled=NOW.isoformat())
        def check(hours):
            return watch.check_rows(dict(records=[]), {'1':entry}, NOW+dt.timedelta(hours=hours))[1]
        self.assertFalse(check(-1))
        self.assertFalse(check(1))
        self.assertTrue(check(2))
        entry['reason']='restricted-or-ineligible'
        self.assertFalse(check(3))

    def test_mirror_payload_must_match_and_retry(self):
        good={'revision':38,'records':[1],'separatePolls':[2]}
        stale=dict(good,separatePolls=[3])
        self.assertFalse(watch.matches_snapshot(stale,good))
        with patch.object(watch,'download',side_effect=[good,stale,good]) as fetch, \
             patch.object(watch.time,'sleep'),patch.object(watch,'browser_check',return_value='ok'):
            self.assertFalse(watch.check_live(good,2)[1])
            self.assertEqual(fetch.call_count,3)
        with patch.object(watch,'download',return_value=good),patch.object(watch,'browser_check',side_effect=ValueError()):
            self.assertTrue(watch.check_live(good,1)[1])


class RecoveryTests(unittest.TestCase):
    def test_stale_index_and_unavailable_index(self):
        older = ('19683','17417',*ROW[2:])
        newer = ('19685','17419',*ROW[2:])
        with patch.object(sync, 'registry_page', side_effect=[[older,ROW],[ROW,newer]]):
            self.assertEqual(sync.registry_front(), [newer,ROW,older])
        with patch.object(sync,'registry_page',side_effect=[OSError(),[ROW]]):
            self.assertEqual(sync.registry_front(), [ROW])
        with patch.object(sync,'registry_page',side_effect=[OSError(),ValueError()]):
            with self.assertRaises(RuntimeError):
                sync.registry_front()
        with patch.object(sync,'registry_page',side_effect=[[ROW],[('456',*ROW[1:])]]):
            with self.assertRaisesRegex(ValueError,'conflicting'):
                sync.registry_front()

    def test_missing_registry_is_independent_of_review(self):
        rows=[ROW, ('1','42',*ROW[2:-1],'서울'), ('2','43',*ROW[2:7],'2026-11-01','전국')]
        for queue in ({}, {'17418':{'register':2}}):
            self.assertEqual(watch.missing_registrations(rows,queue,NOW),['17418'])
        self.assertEqual(watch.missing_registrations(rows,{'17418':{'register':19684}},NOW),[])
        with patch.object(watch,'check_index',return_value=['17418']), patch.object(sync,'main') as retry, \
             patch.object(Path,'read_text',return_value='{}'),patch.dict(sync.os.environ,{}):
            watch.reconcile()
            retry.assert_called_once()

    def test_only_detail_fails_then_recovers_without_erasing_other_pending(self):
        class Clock(dt.datetime):
            @classmethod
            def now(cls,tz=None):
                return NOW
        pending = {'17417':dict(status='check-release',registered='2026-12-18', register=19683,missing=['national'])}
        with tempfile.TemporaryDirectory() as d, chdir(d), patch.object(sync.dt,'datetime',Clock), \
             patch.object(sync,'restricted',return_value=False),patch.object(sync,'scan',return_value=[ROW]), \
             patch.object(sync,'weekly_candidates',return_value=[]),patch.object(sync,'get',side_effect=[OSError(),DETAIL.encode()]), \
             patch.object(support,'rendered',return_value=None):
            sync.POLL_FILE.write_text('{"revision":3,"records":[]}')
            path = Path('poll-review.json')
            path.write_text(json.dumps(pending))
            self.assertEqual(sync.main(),90)
            self.assertEqual(json.loads(path.read_text())['17418']['reason'],'source-unavailable')
            sync.main()
            q=json.loads(path.read_text())
            self.assertEqual(q['17418']['reason'],'awaiting-public-source')
            self.assertEqual(q['17417'],pending['17417'])
            self.assertEqual(json.loads(sync.POLL_FILE.read_text())['revision'],3)

    def test_broken_news_cache_and_partial_rows(self):
        with tempfile.TemporaryDirectory() as d, chdir(d):
            for raw in ('{', '[]','{"articles":null}'):
                Path('news.json').write_text(raw)
                self.assertEqual(sync.news_items('news.json','articles'),[])
            item=dict(title='여론조사',url='https://www.yna.co.kr/a')
            Path('news.json').write_text(json.dumps({'articles':[None,{},dict(item,url='https://['),item]}))
            self.assertEqual(sync.news_items('news.json','articles'),[item])
        old=dict(sample=10,ageLabels=['a','b','c'],ages=[[3,None,55],[2],[5,40,59]])
        part=dict(ages=[['a',3,44,55],['b',2],['c',5]])
        updated=support.merge_groups(old,part)
        self.assertEqual(updated['ages'],[[3,44,55],[2],[5,40,59]])
        self.assertFalse(support.merge_groups(dict(old,**updated),part))
        with self.assertRaisesRegex(ValueError,'differs'):
            support.merge_groups(old,dict(ages=[['a',3,44,56],['b',2],['c',5]]))

    def test_party_omission_and_label_spacing(self):
        sample=dict(sample=100,ageLabels=['70세 이상'],ages=[[100,None,58.1]],
                    questions=[['대통령 국정수행 평가 세부 응답']])
        self.assertEqual(support.missing_fields(sample,True),['party'])
        sample['questions'].append(['정당 지지도·호감도'])
        self.assertEqual(support.missing_fields(sample,True),[])
        update=support.merge_groups(sample,{'ages':[['70세이상',100,40,58.1]]})
        self.assertEqual(update['ages'],[[100,40,58.1]])
        self.assertEqual(update['ageLabels'],sample['ageLabels'])
        self.assertFalse(support.merge_groups(sample,{'ages':[['60세이상',100,40,58.1]]}))

    def test_equivalent_wording_does_not_override_order_or_values(self):
        values = [23.7, 8.9, 8.6, 57.3, 1.5]
        labels = ['매우 잘함','잘하는 편','잘못하는 편','매우 잘못함','모름·무응답']
        parsed = [list(x) for x in zip(labels, values)]
        for wording in (
            ['매우 잘하고 있다','잘하고 있는 편이다','잘못하고 있는 편이다','매우 잘못하고 있다','잘 모르겠다'],
            ['아주 잘하고 있다','다소 잘하고 있다','다소 잘못하고 있다','아주 잘못하고 있다','잘 모름'],
            labels[:4] + ['모름']):
            prior = [list(x) for x in zip(wording, values)]
            self.assertTrue(sync.same_approval_detail(prior, parsed))
            prior[0][1] += 0.1
            self.assertFalse(sync.same_approval_detail(prior, parsed))
        self.assertFalse(sync.same_approval_detail(parsed[:-1], parsed))
        self.assertFalse(sync.same_approval_detail(parsed[:4]+[['기타',1.5]], parsed))
        self.assertFalse(sync.same_approval_detail([['매우 잘못함',23.7]]+parsed[1:], parsed))

    def test_unlabelled_default_group_requires_matching_order_and_counts(self):
        for key, names in support.DEFAULT_GROUP_LABELS.items():
            data = {key: [[10] for name in names], 'sample': len(names)*10}
            rows = [[name,10,25,73] for name in names]
            self.assertEqual(support.merge_groups(data,{key:rows})[key][0], [10,25,73])
            self.assertFalse(support.merge_groups(data,{key:rows[::-1]}))
            rows[0][1] = 11
            with self.assertRaisesRegex(ValueError, 'partial breakdown'):
                support.merge_groups(data,{key:rows})
