import datetime as dt
import unittest
from unittest.mock import patch
import poll_sync as sync


NOW = dt.datetime(2026, 12, 22, 1, tzinfo=sync.KST)
ROW = ('19684', '17418', '(주)여론조사꽃', '여론조사꽃', '무선 ARS',
       '무선전화번호RDD', '정당지지도', '2026-12-19', '전국')
DETAIL = """
등록 글번호 17418 여론조사 명칭 전국 조사의뢰자 조사기관 자체 여론조사꽃
조사기관명 (주)여론조사꽃 공동조사기관명 조사지역 전국
조사일시 2026-12-18 18시 2026-12-19 11시 조사일수
조사대상 전국 만 18세 이상 남녀 표본의 크기
조사방법1 무선 ARS 100% 피조사자 선정방법
응답완료 사례수 (I) 합계 0 접촉률
응답완료 사례수 (I) 합계 1005 전체 합계 190677 전체 응답률 2.1%
표본오차 95% 신뢰수준에 ±3.1%P
최초 공표·보도 지정일시 2026-12-21 06시 00분
전체질문지 자료 survey.pdf 결과분석 자료
"""


class RegistryTests(unittest.TestCase):
    def test_detail(self):
        info = sync.metadata(ROW, sync.Page(DETAIL))
        self.assertEqual(info['sample'], 1005)
        self.assertEqual(info['scheduled'].hour, 6)
        self.assertEqual(info['end'], '2026-12-19')
        self.assertEqual(info['rate'], 2.1)
        for old, new in [('17418', '17417'), ('조사지역 전국', '조사지역 서울'),
                         ('1005', '0'), ('2026-12-21', '2026-12-17')]:
            with self.assertRaises(ValueError):
                sync.metadata(ROW, sync.Page(DETAIL.replace(old, new)))

    def test_pagination(self):
        def listing(key, area, day):
            fields = (*ROW[1:7], day, area)
            cells = ''.join(f'<span class="col">{v}</span>' for v in fields)
            return f'<a class="tr row" href="?nttId={key}">{cells}</a>'.encode()
        pages = [listing(3, '서울', '2026-12-19'), listing(3, '서울', '2026-12-19'), listing(2, '전국', '2026-12-17'),
                 listing(1, '전국', '2026-12-01')]
        with patch.object(sync, 'get', side_effect=pages):
            self.assertEqual([r[0] for r in sync.scan(NOW, 14)], ['2'])

    def test_time_and_disclosure(self):
        info = sync.metadata(ROW, sync.Page(DETAIL))
        self.assertFalse(sync.clear_for_release(info, sync.Page(DETAIL), NOW))
        ready = sync.Page(DETAIL+' 표.pdf')
        self.assertFalse(sync.clear_for_release(info, ready, NOW-dt.timedelta(days=1)))
        self.assertTrue(sync.clear_for_release(info, ready, NOW))
        self.assertFalse(sync.clear_for_release(info, sync.Page(DETAIL+' 표.pdf 공표 불가'), NOW))

    def test_samples_remain_independent(self):
        old = dict(id='sample', agency='여론조사꽃', client='여론조사꽃 자체조사',
                   method='무선 ARS 100% RDD',population='전국 만 18세 이상',
                   regNo=17405,register=19668,to='2026-12-12',release='2026-12-14',
                   trend=[['2026-12-14','12.11~12',40,55,'https://www.yna.co.kr/a']],
                   reportedRates={'release':'2026-12-14'},relatedSurveys=[{'regNo':123}])
        polls = dict(records=[old], revision=5, separatePolls=[dict(id='separate',sample=2517)])
        info = sync.metadata(ROW, sync.Page(DETAIL))
        self.assertIs(sync.series_for(ROW, sync.Page(DETAIL), polls), old)
        self.assertIsNone(sync.series_for(ROW, sync.Page(DETAIL.replace('100%', '92%')), polls))
        args = (polls,old,info,NOW,(44.3,52.1,3.6),'https://www.yna.co.kr/b',{},[])
        sync.publish(*args)
        updated = polls['records'][0]
        self.assertEqual(updated['sample'],1005)
        self.assertNotIn('relatedSurveys',updated)
        self.assertNotIn('reportedRates',updated)
        self.assertEqual(len(updated['trend']),2)
        self.assertEqual(polls['revision'],6)
        self.assertEqual(polls['separatePolls'],[dict(id='separate',sample=2517)])
        with self.assertRaises(ValueError):
            sync.publish(*args)

    def test_coverage(self):
        info = sync.metadata(ROW,sync.Page(DETAIL))
        text = ('<meta property="article:published_time" content="2026-12-21T09:30:00+09:00">'
                '여론조사꽃 18~19일 전국 성인 1,005명 대상 ARS 대통령 직무평가 긍정 40.2%, 부정 57.3%')
        def match(body):
            return sync.matches_report(sync.Page(body),dict(agency='여론조사꽃',client='자체조사',method='ARS'),
                                       info,(40.2,57.3,2.5))
        self.assertTrue(match(text))
        for old,new in [('1,005','1,001'),('ARS','전화면접'),('57.3%', '57.3%p'),('12-21','12-22'),('T09:', 'T05:')]:
            self.assertFalse(match(text.replace(old,new)))

    def test_counts(self):
        fields = ['등록 글번호','123','연령대별','18~29세','24','26','30대','22','20',
                  '지역별','서울','18','11','인천·경기','28','35','조사방법']
        page = sync.Page('<td>'.join(fields))
        self.assertEqual(sync.sample_groups(page,46)['ages'], [('18~29세',24), ('30대',22)])
        self.assertEqual(sync.sample_groups(page,45), {})

    def test_totals(self):
        self.assertFalse(sync.valid_levels((30.1,68.2,0.7)))
        self.assertTrue(sync.valid_levels((30.1,68.2,1.7)))
        self.assertFalse(sync.valid_levels((55,48,-3)))
        self.assertFalse(sync.valid_levels((32,65)))

    def test_layout(self):
        nums = sync.parse_numbers('합계 1,001 1,001 29.1% 70.4% 17.2% 11.9% 9.6% 60.8% 0.5%')
        self.assertEqual(sync.unpack('kir-newscj-ars',nums,1001)[0],(29.1,70.4,0.5))
        self.assertIsNone(sync.unpack('kir-newscj-ars',nums,1000))
        self.assertIsNone(sync.unpack('jowon',nums,1001))
        self.assertIsNone(sync.unpack('kir-newscj-ars',nums[:-1],1001))
        self.assertIsNone(sync.unpack('kir-newscj-ars',nums[:4]+[22.2]+nums[5:],1001))

    def test_only_matching_question(self):
        body = ('대통령 국정 평가\n조사 완료 가중값 잘하고 모름 긍정 부정\n'
                '합계 1,001 1,001 29.1% 70.4% 17.2% 11.9% 9.6% 60.8% 0.5%\n'
                '서울 200 199 31.0 65.0 11.0 20.0 15.0 50.0 4.0')
        groups = {'districts':[('서울',200),('경기',801)]}
        levels, detail, data = sync.read_table('kir-newscj-ars',body,1001,groups)
        self.assertEqual(levels,(29.1,70.4,0.5))
        self.assertEqual(data['districts'],[['서울',200,31.,65.],['경기',801]])
        for text in [body.replace('대통령 국정 평가','정당 지지도'),
                     body+'\f'+body.replace('29.1','29.2'),
                     body.replace('1,001','1,002')]:
            with self.assertRaises(ValueError):
                sync.read_table('kir-newscj-ars',text,1001,groups)

    def test_replay(self):
        from copy import deepcopy
        polls = dict(revision=1,separatePolls=[dict(id='separate',sample=2517)])
        old = dict(id='flower-ars',agency='여론조사꽃',client='여론조사꽃 자체조사',
                   method='무선 ARS 100% RDD',population='전국 만 18세 이상')
        old.update(regNo=17405, register=19668, release='2026-12-14', to='2026-12-12',
                   trend=[['2026-12-14','12.11~12',40,55,'https://www.yna.co.kr/a']])
        polls['records'] = [old]
        before = deepcopy(polls)
        page = sync.Page(DETAIL+'결과.pdf')
        info = sync.metadata(ROW, page)
        table = ('대통령 국정수행 평가\n조사 완료 가중값 모름 잘하고\nⓐ ⓑ ⓒ ⓓ ⓐ+ ⓑ ⓒ+ ⓓ\n'
                 '전체 (1005) 20.0 10.0 20.5 47.5 30.0 68.0 2.0 (1005)')
        args = ROW,page,info,table,polls,NOW
        # Official NESDC PDF alone suffices once public, past scheduled release, and verified.
        with patch.object(sync,'coverage',return_value=None), patch.object(sync,'early_result',return_value=None):
            self.assertEqual(sync.sync_record(*args,old),'new wave verified')
        self.assertEqual(polls['records'][0]['trend'][-1][4], sync.detail_url(ROW[0]))
        self.assertEqual(sync.sync_record(*args,polls['records'][0]),'verified current record')
        self.assertEqual(polls['revision'],before['revision']+1)
        self.assertEqual(polls['separatePolls'],before['separatePolls'])
        self.assertEqual(len(polls['records'][0]['questions']),1)
        # When media coverage is also available, prefer the article URL as the trend source.
        polls2 = deepcopy(before)
        with patch.object(sync,'coverage',return_value='https://www.yna.co.kr/b'):
            self.assertEqual(sync.sync_record(ROW,page,info,table,polls2,NOW,polls2['records'][0]),'new wave verified')
        self.assertEqual(polls2['records'][0]['trend'][-1][4], 'https://www.yna.co.kr/b')

    def test_flower_missing_title_font(self):
        header = ('매우 잘 매우 잘 잘하는 잘하고 가중값 Base=전체 조사 잘하고 못하는 잘 못하고 못하고 '
                  '모름 사례수 ⓐ ⓑ ⓒ ⓓ ⓐ+ ⓑ ⓒ+ ⓓ\n')
        row = '(1005) 21.3 9.9 9.4 58.6 31.2 68.0 0.8'
        sheet = header+'전체 '+row+' (1005)\n'
        data = ('2. (1)\n'+sheet+'서울 (189) 21.4 8.0 10.4 59.7 29.4 70.1 0.5 (186)\f'
                '2. (2)\n'+sheet+'\f2. (3)\n'+header+'182차(12/18~12/19) '+row)
        def parse(body):
            return sync.flower_approval('flower-ars',body,1005,{'districts':[('서울',189)]},
                                        dict(start='2026-12-18',end='2026-12-19'))
        levels, _, g = parse(data)
        self.assertEqual(levels,(31.2,68.,.8))
        self.assertEqual(g['districts'],[['서울',189,29.4,70.1]])
        for edited in [data.replace('31.2','31.1',1),data.replace('12/19','12/18'),
                       data.replace('잘하고','찬성'),data.replace('2. (2)','4. (2)'),
                       data.replace('1005','1006'),data.split('\f')[0]]:
            with self.assertRaises(ValueError):
                parse(edited)


    def test_before_attachment(self):
        info = sync.metadata(ROW, sync.Page(DETAIL))
        old = dict(id='flower-ars', agency='여론조사꽃',client='여론조사꽃 자체조사', method='ARS')
        self.assertTrue(sync.public_registration(info, sync.Page(DETAIL), NOW))
        self.assertFalse(sync.public_registration(info, sync.Page(DETAIL+' 공표 불가'), NOW))
        self.assertFalse(sync.public_registration(info, sync.Page(DETAIL), NOW-dt.timedelta(days=1)))
        text = ('<meta property="article:published_time" content="2026-12-21T10:30:00+09:00">'
                '여론조사꽃 전화면접조사에서 대통령 국정평가 긍정 36.8%, 부정 62.7%, 모름 0.5%. '
                'ARS 조사 이 대통령 국정운영 긍정평가는 31.2%로 하락, 부정평가는 62.6%에서 68.0%로 상승. 모름·유보는 0.8%. '
                '전화면접조사 18, 19일 전국 만 18세 이상 남녀 1,001명. ARS 조사 같은 기간 전국 성인 1,005명.')
        def read(s, record=old, meta=info):
            return sync.report_levels(sync.Page(s),record,meta,NOW)
        self.assertEqual(read(text), (31.2,68,.8))
        self.assertEqual(read(text,dict(old,id='flower-cati',method='전화면접'),dict(info,sample=1001)),(36.8,62.7,.5))
        for src, dst in [('1,005','1100'),('0.8%',''),('0.8%','8%'),('12-21','12-22'),
                         ('T10:', 'T05:'),('18, 19일','16, 17일'),('31.2%', '31.2%p'),
                         ('여론조사꽃','다른기관'), ('ARS 조사 같은 기간', '같은 기간')]:
            self.assertIsNone(read(text.replace(src,dst)), src)
        single = text.split('전화면접조사')[0] + ' 대통령 지지율 31.2%, 부정 68%, 모름 0.8%. 18일과 19일 전국 성인 1005명 무선 ARS'
        self.assertEqual(read(single), (31.2,68,.8))
        self.assertIsNone(read(single.replace('ARS','전화면접')))
        self.assertIsNone(read(single.replace('지지율','정당지지도')))

    def test_same_day_then_pdf(self):
        from pathlib import Path
        import json
        import tempfile
        from contextlib import chdir
        old = dict(id='flower-ars',agency='여론조사꽃',client='여론조사꽃 자체조사',
                   method='무선 ARS 100% RDD',population='전국 만 18세 이상',
                   regNo=17405,register=19668,to='2026-12-12',release='2026-12-14',
                   trend=[['2026-12-14','12.11~12',40,55,'https://www.yna.co.kr/a']])
        table = ('대통령 국정수행 평가\n조사 완료 가중값 모름 잘하고\nⓐ ⓑ ⓒ ⓓ ⓐ+ ⓑ ⓒ+ ⓓ\n'
                 '전체 (1005) 21.3 9.9 9.4 58.6 31.2 68.0 0.8 (1005)\n'
                 '서울 (1005) 21.3 9.9 9.4 58.6 31.2 68.0 0.8 (1005)')
        class Clock(dt.datetime):
            @classmethod
            def now(cls,tz=None):
                return NOW.replace(day=21,hour=12)
        with tempfile.TemporaryDirectory() as temp, chdir(temp), \
             patch.object(sync.dt,'datetime',Clock), patch.object(sync,'scan',return_value=[ROW]), \
             patch.object(sync,'restricted',return_value=False),patch.object(sync,'get') as fetch, \
             patch.object(sync,'early_result',return_value=((31.2,68.,.8),'https://www.yna.co.kr/b')) as early, \
             patch.object(sync,'sample_groups',return_value={'districts':[('서울',1005)]}), \
             patch.object(sync,'result_pdf',return_value=table) as pdf, \
             patch.dict(sync.os.environ,TRIGGER='5,15'):
            sync.POLL_FILE.write_text(json.dumps(dict(revision=1,records=[old])))
            fetch.return_value = DETAIL.encode()
            sync.main()
            sync.main()
            early.assert_called_once()
            pdf.assert_not_called()
            self.assertEqual(json.loads(sync.POLL_FILE.read_text())['revision'],2)
            self.assertEqual(json.loads(Path('poll-review.json').read_text())['17418']['status'],'national-only')
            fetch.return_value = (DETAIL+' 결과.pdf').encode()
            pdf.return_value = table.replace('31.2','31.1')
            sync.main()
            self.assertEqual(json.loads(sync.POLL_FILE.read_text())['revision'],2)
            pdf.return_value = table
            sync.main()
            sync.main()
            result = json.loads(sync.POLL_FILE.read_text())
            self.assertEqual(result['revision'],3)
            self.assertEqual(len(result['records'][0]['trend']),2)
            self.assertEqual(result['records'][0]['districts'],[[1005,31.2,68.]])
            self.assertEqual(len(result['records'][0]['questions']),1)

    def test_discover_and_match_public_reports(self):
        info = sync.metadata(ROW, sync.Page(DETAIL))
        old = dict(id='flower-ars', agency='여론조사꽃', client='여론조사꽃 자체조사', method='ARS')
        feed = '<item><title>여론조사꽃</title><link>https://www.businesspost.co.kr/BP?x=1&amp;y=2</link></item>'
        section = '<a href="/articles/1234"><span>대통령 지지율</span></a>'
        report = '여론조사꽃 18~19일 전국 성인 1005명 ARS 대통령 국정평가 긍정 31.2%, 부정 68%, 모름 0.8%.'
        def public(url):
            if url.endswith('.xml'):
                return feed.encode()
            if 'categories' in url:
                return section.encode()
            if 'wikitree' in url:
                return ('작성일 2026-12-21 11:34 ' + report).encode()
            return ('2026-12-21 10:30:00 ' + report).encode()
        self.addCleanup(sync.extra_links.cache_clear)
        self.addCleanup(sync.report_page.cache_clear)
        with patch.object(sync, 'get', side_effect=public), \
             patch.object(sync.Path, 'read_text', return_value='{"pollCandidates":[]}'):
            self.assertEqual(len(sync.extra_links()), 2)
            self.assertIn('x=1&y=2',sync.extra_links()[0])
            self.assertEqual(sync.early_result(old,info,NOW)[0], (31.2,68,.8))
            sync.report_page.cache_clear()
            def mismatch(url):
                body = public(url)
                return body.replace(b'31.2%',b'27.2%').replace(b'68%',b'72%') if 'wikitree' in url else body
            with patch.object(sync,'get',side_effect=mismatch):
                with self.assertRaisesRegex(ValueError,'conflicting published totals'):
                    sync.early_result(old,info,NOW)

    def test_fair_before_pdf_without_rss_or_published_meta(self):
        old = dict(id='fair', agency='여론조사공정', client='펜앤마이크', method='무선 ARS 100% RDD')
        when = dt.datetime(2026,12,29,8,tzinfo=sync.KST)
        info = dict(start='2026-12-27',end='2026-12-28',sample=1003,scheduled=when)
        home = 'https://www.pennmike.com/'
        link = home+'news/articleView.html?idxno=135474'
        section = ('<a href="/other">李 미국 순방 긍정 33.5% [펜앤여론조사]</a>'
                   '<a href="/news/articleView.html?idxno=135474">'
                   '<b>李 긍정 31.7% vs 부정 66.6%</b> [펜앤여론조사]</a>')
        report = ('입력 2026.12.29 08:05 수정 2026.12.29 08:08 '
                  '펜앤마이크 의뢰 여론조사공정(주) 27일과 28일 이틀간 전국 만18세 이상 남녀 1천3명 '
                  '대통령의 국정운영에 대한 평가를 물은 결과, 긍정평가는 31.7%(매우 23.6%, 다소 8.1%), '
                  '부정평가는 66.6%(다소 6.3%, 매우 60.3%)였다. ‘잘 모르겠다’는 1.7%였다. 무선 ARS')
        now = when+dt.timedelta(minutes=6)
        def read(body, clock=now):
            sync.report_page.cache_clear()
            with patch.object(sync, 'get', side_effect=lambda url: {home:section,link:body}[url].encode()):
                return sync.early_result(old,info,clock)
        self.addCleanup(sync.report_page.cache_clear)
        with patch.object(sync,'extra_links',return_value=()), \
             patch.object(sync.Path,'read_text',return_value='{"pollCandidates":[]}'):
            self.assertEqual(read(report), ((31.7,66.6,1.7),link))
            self.assertIsNone(read(report,when))
            for a,b in [('입력','수정'),('08:05','07:59'),('1천3명','1천5명'),
                        ('27일','26일'),('국정운영','미국순방'),('1.7%','3.5%'),
                        ('무선 ARS','전화면접'),('여론조사공정','다른기관')]:
                self.assertIsNone(read(report.replace(a,b)),a)

    def test_pending_publication_windows(self):
        delta = dt.timedelta
        retry = sync.followup_delay
        self.assertEqual(retry(NOW + delta(seconds=70), 'check-release', NOW), 75)
        self.assertEqual(retry(NOW + delta(minutes=15), 'check-release', NOW), 300)
        self.assertEqual(retry(NOW - delta(minutes=12), 'check-source', NOW), 300)
        self.assertIsNone(retry(NOW - delta(hours=2), 'check-source', NOW))
        self.assertIsNone(retry(NOW + delta(hours=1), 'check-release', NOW))
        self.assertIsNone(retry(NOW, 'national-only', NOW))
        for h in (24, 48):
            self.assertEqual(retry(NOW - delta(hours=h), 'national-only', NOW), 300)
        for status in ('verified current record', 'separate-or-other', 'older'):
            self.assertIsNone(retry(NOW, status, NOW))

    def test_kpi_numbered_question(self):
        series = 'zerotoone-kpinews-ars'
        table = ('국정운영 평가\nQ2. 대통령의 국정운영에 대해\n\f'
                 '■ 표2. 국정운영 평가\n매우\n조사완료 가중값 적용 매우 잘하고 잘하는 잘못하는\n'
                 '구분 잘못하고 잘 모르겠다\n사례수 (명) 사례수 (명) 있다 편이다 편이다 있다\n'
                 '[전체] (1,004) (1,004) 16.0 11.3 17.0 54.1 1.6\n'
                 '30대 (148) (152) 8.0 5.6 22.5 63.3 0.6')
        unrelated = table.split('\f')[1].replace('표2. 국정운영 평가', '표3. 대법원장 직무 수행 평가')
        got = sync.read_table(series,table+'\f'+unrelated,1004,{'ages':[('30대',148)]})
        self.assertEqual(got, ((27.3,71.1,1.6),(16.,11.3,17.,54.1,1.6),{'ages':[['30대',148,13.6,85.8]]}))
        for invalid in (table.replace('Q2.', 'Q3.'), table.replace('대통령', '대법원장'),
                        table.replace('54.1', '59.1'),table.replace('1,004', '1,003'),
                        table.replace('잘하는 잘못하는','잘못하는 잘하는'),table+'\f'+table):
            with self.assertRaises(ValueError):
                sync.read_table(series,invalid,1004,{})

    def test_researchwell_requires_consistent_cross_tabs(self):
        series = 'researchwell-newdaily-ars'
        title = '2 국정 운영 지지도\n문2) 대통령의 직무 수행에 대해\f'
        a = ('【표2-1】 국정 운영 지지도\n조사 가중값 잘못하 매우\n매우 잘하는 잘 긍정 부정\n'
             '완료 적용 는 잘못하\n잘하고 편이다 모르겠 평가 평가\n사례수 사례수 편이다 고\n'
             '있다(1) (2) 다 (1)+(2) (3)+(4)\n(명) (명) (3) 있다(4)\n'
             '전 체 (1000) (1000) 20.3 13.3 9.0 53.3 4.1 33.6 62.3')
        b = a.replace('2-1','2-2')
        got = sync.read_table(series,title+a+'\f'+b,1000,{})
        self.assertEqual(got[:2], ((33.6,62.3,4.1),(20.3,13.3,9.,53.3,4.1)))
        for invalid in (a+'\f'+b, title+a, title+a+'\f'+a,
                        title+a+'\f'+b.replace('20.3','20.4').replace('13.3','13.2'),
                        title+a+'\f'+b.replace('62.3','63.3'),
                        title+a+'\f'+b.replace('긍정 부정','부정 긍정')):
            with self.assertRaises(ValueError):
                sync.read_table(series,invalid,1000,{})


class KsoiTests(unittest.TestCase):
    def test_registry_aliases_and_source_separation(self):
        name = '케이에스오아이 주식회사(한국사회여론연구소)'
        row = ('19687','17421',name,name,'무선 ARS','무선전화번호가상번호')
        page = sync.Page('조사방법1 무선 ARS 100%')
        old = dict(id='ksoi-ars',agency='한국사회여론연구소(KSOI)',
                   client='한국사회여론연구소 자체조사',method='무선 전화 자동응답(ARS) 100% · 휴대전화 가상번호')
        self.assertIs(sync.series_for(row,page,{'records':[old]}),old)
        self.assertIsNone(sync.series_for((*row[:3],'폴리뉴스',*row[4:]),page,{'records':[old]}))
        self.assertIsNone(sync.series_for(row,sync.Page('조사방법1 무선 ARS 95.3%'),{'records':[old]}))
        self.assertTrue(sync.agency_title_match(old,'[KSOI] 정기 조사'))

    def test_ksoi_pdf_has_matching_national_rows(self):
        header = '【 표 4 】 이재명 대통령 국정운영 평가\n사례수 조사 가중값 긍정 부정 잘 모름 계\n'
        table = header + '전체 (1011) (1011) 17.3 10.9 11.1 57.2 3.5 28.1 68.4 3.5 100.0\n'
        self.assertEqual(sync.read_ksoi_table(table+'\f'+table,1011,{})[0],(28.1,68.4,3.5))
        for bad in [table,table+'\f'+table.replace('1011','1010'),table+'\f'+table.replace('3.5 100','3.8 100'),table+'\f'+table.replace('28.1','28.2')]:
            with self.assertRaises(ValueError):
                sync.read_ksoi_table(bad,1011,{})


class CrossMonthAndSeriesTests(unittest.TestCase):
    def test_cross_month_and_year_reports(self):
        old = dict(id='mediatomato-newstomato-ars', agency='미디어토마토', client='뉴스토마토',
                   method='무선 전화 자동응답(ARS) 100% · 무작위 번호 추출(RDD)')
        info = dict(start='2026-12-30', end='2027-01-01', sample=1004,
                    scheduled=dt.datetime(2027, 1, 2, 6, 0, tzinfo=sync.KST))
        now = dt.datetime(2027, 1, 2, 12, 0, tzinfo=sync.KST)
        body = ('<meta property="article:published_time" content="2027-01-02T09:00:00+09:00">'
                '뉴스토마토 의뢰 미디어토마토 12월 30일~1월 1일 전국 성인 1,004명 ARS '
                '대통령 국정수행 긍정평가 32.5%, 부정평가 63.1%, 잘 모름 4.4%')
        self.assertEqual(sync.report_levels(sync.Page(body), old, info, now), (32.5, 63.1, 4.4))
        self.assertTrue(sync.matches_report(sync.Page(body), old, info, (32.5, 63.1, 4.4)))
        # Same-month survey released in the next month (Dec 29-30 -> Jan 2)
        info2 = dict(start='2026-12-29', end='2026-12-30', sample=1004,
                     scheduled=dt.datetime(2027, 1, 2, 6, 0, tzinfo=sync.KST))
        body2 = body.replace('12월 30일~1월 1일', '29~30일')
        self.assertEqual(sync.report_levels(sync.Page(body2), old, info2, now), (32.5, 63.1, 4.4))
        self.assertTrue(sync.matches_report(sync.Page(body2), old, info2, (32.5, 63.1, 4.4)))

    def test_nbs_and_hangil_mixed_series_match(self):
        nbs = dict(id='nbs', agency='전국지표조사(NBS)',
                   client='한국리서치·케이스탯리서치·코리아리서치인터내셔널·엠브레인퍼블릭 공동 자체조사',
                   method='통신 3사 휴대전화 가상번호 무작위 추출 · 무선 전화면접 100%')
        hangil_poly = dict(id='hangil-kna25-polynews-mixed-ars', agency='한길리서치',
                           client='KNA25·폴리뉴스', method='무선 ARS 95.3% · 유선 ARS 4.7% (RDD)')
        hangil_kuki = dict(id='hangil', agency='한길리서치',
                           client='쿠키뉴스', method='무선 ARS 97.8% · 유선 전화면접 2.2% (RDD)')
        polls = {'records': [nbs, hangil_poly, hangil_kuki]}
        nbs_row = ('19662', '17399', '(주)한국리서치',
                   '(주)한국리서치/케이스탯리서치/(주)코리아리서치인터내셔널/(주)엠브레인퍼블릭',
                   '무선전화면접', '무선전화번호가상번호')
        self.assertIs(sync.series_for(nbs_row, sync.Page('조사방법 1 무선전화면접 100 %'), polls), nbs)
        poly_row = ('19686', '17420', '한길리서치', 'KNA25/폴리뉴스', '무선 ARS', '무선전화번호 RDD')
        poly_page = sync.Page('조사방법 1 무선 ARS 95.3 % ... 조사방법 2 유선 ARS 4.7 %')
        self.assertIs(sync.series_for(poly_row, poly_page, polls), hangil_poly)
        kuki_row = ('19674', '17410', '한길리서치', '쿠키뉴스', '무선 ARS', '무선전화번호 RDD')
        kuki_page = sync.Page('조사방법 1 무선 ARS 97.8 % ... 조사방법 2 유선 전화면접 2.2 %')
        self.assertIs(sync.series_for(kuki_row, kuki_page, polls), hangil_kuki)
        # Wrong secondary method must not match.
        self.assertIsNone(sync.series_for(kuki_row, poly_page, polls))


class HangilNbsRealmeterTests(unittest.TestCase):
    def test_hangil_table_and_leading_dot_decimals(self):
        table = (
            '문1) 선생님은 이재명 대통령의 국정수행에 대해 어떻게 평가하십니까?\n'
            '합계 ① 아주 ② 다소 ①+② ③+④ ③ 다소 ④ 아주 ⑤\n'
            '조사 가중값 잘하고 잘하고 잘 함 잘 못함 잘못하고 잘못하고 잘모름\n'
            '완료 적용 % % % % % % %\n'
            '전체 1,093 1,093 25.4 8.7 34.1 65.0 6.5 58.5 .9\n'
            '18-20대 159 157 27.7 5.9 33.5 63.3 5.6 57.7 3.2\n'
            '서울 225 203 20.8 4.4 25.2 73.5 7.2 66.4 1.3\n'
            '\f문2) 선생님께서 지지하시는 당은 다음 중 어느 당입니까?\n'
            '합계 ① 더불어 ② 국민의힘 ③ 조국 ④ 진보당 ⑤ 개혁신당 ⑥ 기타 ⑦ 지지 정당이 없다 ⑧ 잘모름\n'
            '전체 1,093 1,093 34.1 29.2 4.8 1.4 2.9 4.1 20.5 3.0\n'
        )
        groups = {'ages': [('18~29세', 159)], 'districts': [('서울', 225)]}
        levels, detail, dem = sync.read_table('hangil-kna25-polynews-mixed-ars', table, 1093, groups)
        self.assertEqual(sync.read_table('hangil-kna25-mixed-ars', table, 1093, groups),
                         (levels, detail, dem))
        with self.assertRaises(ValueError):
            sync.read_table('hangil-kna25-mixed-ars', table.replace('①+②','②+③'), 1093, groups)
        self.assertEqual(levels, (34.1, 65.0, 0.9))
        self.assertEqual(detail, (25.4, 8.7, 6.5, 58.5, 0.9))
        self.assertEqual(dem['ages'], [['18~29세', 159, 33.5, 63.3]])
        self.assertEqual(dem['districts'], [['서울', 225, 25.2, 73.5]])
        party = sync.hangil_party(table, 1093, 'https://www.nesdc.go.kr/a')
        self.assertEqual(len(party), 1)
        self.assertEqual(party[0][2][0], ['더불어민주당', 34.1])

    def test_nbs_table_ignores_policy_and_trust_pages(self):
        approval = (
            '[표 1] 국정운영 평가\n'
            '[문 1] 선생님께서는 이재명 대통령이 일을 잘하고 있다고 생각하십니까? 잘못하고 있다고 생각하십니까?\n'
            '전체 조사완료 가중값 ① 매우 ② 잘하는 ③ 잘못하는 ④ 매우 모름/무응답 ①+② ③+④ 계\n'
            '▣ 전체 ▣ (1,001) (1,001) 19 24 19 28 9 43 48 100\n'
            '연령 18-29 (145) (144) 4 20 29 23 23 24 53 100 세\n'
            '거주지역 서울 (187) (186) 13 27 14 36 9 40 51 100\n'
        )
        policy = approval.replace('[표 1] 국정운영 평가', '[표 4-1] 주요 정책 과제 평가 - 대북 정책')
        party_page = (
            '[표 3] 정당지지도\n'
            '더불어민주당 국민의힘 조국혁신당 개혁신당 진보당 기타 지지하는 정당이 없다 모름/무응답 계\n'
            '▣ 전체 ▣ (1,001) (1,001) 35 26 3 2 1 1 32 1 100\n'
        )
        groups = {'ages': [('18~29세', 145)], 'districts': [('서울', 187)]}
        levels, detail, dem = sync.read_table('nbs', approval + '\f' + policy + '\f' + party_page, 1001, groups)
        self.assertEqual(levels, (43, 48, 9))
        self.assertEqual(detail, (19, 24, 19, 28, 9))
        self.assertEqual(dem['ages'], [['18~29세', 145, 24, 53]])
        self.assertEqual(dem['districts'], [['서울', 187, 40, 51]])
        party = sync.nbs_party(approval + '\f' + party_page, 1001, 'https://www.nesdc.go.kr/b')
        self.assertEqual(len(party), 1)
        self.assertEqual(party[0][2][0], ['더불어민주당', 35])

    def test_realmeter_party_pdf_and_weekly_article(self):
        table = (
            '제2장 조사 결과\n'
            '◈\ufffd 정당\ufffd 지지도\n'
            '더불어민주당 국민의힘 조국혁신당 진보당 개혁신당 기타정당 없음 잘 모름 무당층\n'
            '◈ 전체 ◈ (1000)(1000) 31.3 44.7 5.1 1.1 2.4 2.7 11.6 1.1 12.7\n'
        )
        party_rows, nonparty = sync.read_realmeter_party(table, 1000)
        self.assertEqual(nonparty, 12.7)
        self.assertEqual(party_rows[0], ['더불어민주당', 31.3])
        self.assertEqual(party_rows[1], ['국민의힘', 44.7])
        parent = dict(id='realmeter-asiae-weekly-ars', agency='리얼미터', client='아시아경제',
                      release='2026-12-21', to='2026-12-18', trend=[])
        body = (
            '<meta property="article:published_time" content="2026-12-28T08:00:00+09:00">'
            '리얼미터가 아시아경제 의뢰로 12월 21~25일 전국 만 18세 이상 유권자 2,508명을 대상으로 '
            '무선(100%) 자동응답(ARS) 방식으로 조사한 결과(응답률 3.4%, 표본오차 ±2.0%p) '
            '대통령 국정수행 긍정평가는 30.5%, 부정평가는 67.5%, 잘 모름은 2.0%였다. '
            '매우 잘함 20.1%, 잘하는 편 10.4%, 잘못하는 편 9.0%, 매우 잘못함 58.5%.'
        )
        parsed = sync.parse_realmeter_weekly_article(
            sync.Page(body), parent, dt.datetime(2026, 12, 28, 10, 0, tzinfo=sync.KST))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed['start'], '2026-12-21')
        self.assertEqual(parsed['end'], '2026-12-25')
        self.assertEqual(parsed['sample'], 2508)
        self.assertEqual(parsed['levels'], (30.5, 67.5, 2.0))
        self.assertEqual(parsed['detail'], (20.1, 10.4, 9.0, 58.5, 2.0))

    def test_same_day_newscj_breakdown_and_nbs_rounded_reports(self):
        now = dt.datetime(2026, 12, 24, 13, 30, tzinfo=sync.KST)
        kir = dict(id='kir-newscj-ars', agency='코리아정보리서치', client='천지일보',
                   method='무선 전화 자동응답(ARS) 100% · 무작위 번호 추출(RDD)')
        kir_info = dict(start='2026-12-21', end='2026-12-22', sample=1001,
                        scheduled=dt.datetime(2026, 12, 24, 1, 0, tzinfo=sync.KST))
        kir_body = (
            '<meta property="article:published_time" content="2026-12-24T06:00:00+09:00">'
            '천지일보 의뢰로 코리아정보리서치가 지난 21~22일 전국 만 18세 이상 성인 남녀 1001명을 대상으로 '
            '‘이재명 대통령 국정 수행 평가’에 대해 조사한 결과 긍정평가는 ‘매우 잘함’ 20.0%, ‘잘하는 편’ 10.9%를 '
            '합한 30.9%로 집계됐다. 부정평가는 ‘잘못하는 편’ 8.4%, ‘매우 잘못함’ 58.7%를 합한 67.1%로 조사됐다. '
            '모름은 1.9%로 나타났다. 이번 조사는 무선 RDD 자동응답 방식 100%로 실시됐다.'
        )
        self.assertEqual(sync.report_levels(sync.Page(kir_body), kir, kir_info, now), (30.9, 67.1, 1.9))
        self.assertTrue(sync.matches_report(sync.Page(kir_body), kir, kir_info, (30.9, 67.1, 1.9)))

        nbs = dict(id='nbs', agency='전국지표조사(NBS)',
                   client='한국리서치·케이스탯리서치·코리아리서치인터내셔널·엠브레인퍼블릭 공동 자체조사',
                   method='통신 3사 휴대전화 가상번호 무작위 추출 · 무선 전화면접 100%')
        nbs_info = dict(start='2026-12-21', end='2026-12-23', sample=1000,
                        scheduled=dt.datetime(2026, 12, 24, 11, 0, tzinfo=sync.KST))
        khan_body = (
            '<meta property="article:published_time" content="2026-12-24T11:30:00+09:00">'
            '여론조사기관 엠브레인퍼블릭·케이스탯리서치·코리아리서치·한국리서치가 지난 21~23일 유권자 1천명을 '
            '대상으로 진행해 이날 공개한 전국지표조사(NBS) 결과, 이 대통령의 국정 수행에 대한 긍정 평가는 36%로 '
            '나타났다. 같은 기관이 2주 전 실시한 직전 조사보다 7%포인트 하락했다. 부정 평가는 직전 조사보다 '
            '8%포인트 늘어난 56%로 취임 후 최고치를 경신했다. 모름·무응답은 9%로 집계됐다. '
            '이번 조사는 휴대전화 가상번호(100%)를 이용한 전화면접으로 이뤄졌다.'
        )
        kmib_body = (
            '<meta property="article:published_time" content="2026-12-24T11:41:24+09:00">'
            '엠브레인퍼블릭·케이스탯리서치·코리아리서치·한국리서치가 지난 21~23일 전국 만 18세 이상 남녀 1000명을 '
            '대상으로 실시한 NBS 조사 결과 이 대통령이 국정운영을 잘하고 있다는 응답은 36%로 나타났다. '
            '직전 조사인 2주 전(43%)과 비교하면 7% 포인트 떨어졌다. 국정운영을 잘못하고 있다는 응답은 56%로 '
            '직전 조사보다 8% 포인트 상승했다. 긍정 평가와 부정 평가 간 격차는 20% 포인트로 벌어졌다. '
            '모름·무응답 비율은 9%로 집계됐다. 이번 조사는 휴대전화 가상번호(100%)를 이용한 전화면접조사 방식을 활용했다.'
        )
        self.assertEqual(sync.report_levels(sync.Page(khan_body), nbs, nbs_info, now), (36, 56, 9))
        self.assertEqual(sync.report_levels(sync.Page(kmib_body), nbs, nbs_info, now), (36, 56, 9))
        self.assertTrue(sync.matches_report(sync.Page(khan_body), nbs, nbs_info, (36, 56, 9)))
        self.assertTrue(sync.matches_report(sync.Page(kmib_body), nbs, nbs_info, (36, 56, 9)))

    def test_gallup_and_nbs_official_primary_sites(self):
        gallup_info = dict(start='2026-12-15', end='2026-12-17', sample=1004, rate=12.0, margin=3.1,
                           scheduled=dt.datetime(2026, 12, 18, 10, 0, tzinfo=sync.KST))
        gallup_html = (
            '조사 개요 · 조사기간: 2026년 12월 15~17일 · 표본추출: 이동통신 3사 제공 무선전화 가상번호 무작위 추출 '
            '· 응답방식: 전화조사원 인터뷰(CATI) · 조사대상: 전국 만 18세 이상 1,004명 '
            '· 표본오차: ±3.1%포인트(95% 신뢰수준) · 응답률: 12.0% '
            '대통령 직무 수행 평가: 긍정 31%, 부정 61% 한국갤럽이 15~17일 1,004명에게 물은 결과, '
            '31%가 긍정 평가했고 61%는 부정 평가했다. 7%는 의견을 유보했다.'
        )
        self.assertEqual(sync.gallup_primary_parse(gallup_html, gallup_info), (31, 61, 7))
        with self.assertRaises(ValueError):
            sync.gallup_primary_parse(gallup_html.replace('1,004명', '1,000명'), gallup_info)

        nbs_info = dict(start='2026-12-21', end='2026-12-23', sample=1000, rate=15.7, margin=3.1,
                        scheduled=dt.datetime(2026, 12, 24, 11, 0, tzinfo=sync.KST))
        nbs_now = dt.datetime(2026, 12, 24, 11, 5, tzinfo=sync.KST)
        nbs_html = (
            '<meta property="article:published_time" content="2026-12-24T11:00:03+09:00" />'
            '이재명 대통령의 국정운영에 대해 ‘잘하고 있다’(매우+잘함)는 긍정적 평가는 36%, '
            '‘잘못하고 있다’(매우+못함)는 부정적 평가는 56%로 조사됨(모름/무응답 9%). '
            '조사개요 조사지역: 전국 조사기간: 2026년 12월 21일 ~ 12월 23일(3일간) '
            '조사방법: 국내 통신 3사가 제공하는 휴대전화 가상번호(100%)를 이용한 전화면접조사 '
            '표본크기: 1,000명 응답률: 15.7% 표본오차: 95% 신뢰수준에서 ± 3.1% point'
        )
        self.assertEqual(sync.nbs_primary_parse(nbs_html, nbs_info, nbs_now), (36, 56, 9))
        self.assertIsNone(sync.nbs_primary_parse(nbs_html.replace('15.7%', '14.0%'), nbs_info, nbs_now))

        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('questionnaire.pdf', b'%PDF-1.4\nnot-a-table')
            zf.writestr('table.pdf', b'%PDF-1.4\nfake-table')
        nbs_table = (
            '[표 1] 국정운영 평가\n'
            '[문 1] 선생님께서는 이재명 대통령이 일을 잘하고 있다고 생각하십니까? 잘못하고 있다고 생각하십니까?\n'
            '전체 조사완료 가중값 ① 매우 ② 잘하는 ③ 잘못하는 ④ 매우 모름/무응답 ①+② ③+④ 계\n'
            '▣ 전체 ▣ (1,000) (1,000) 15 21 19 37 9 36 56 100\n'
            '연령 18-29 (145) (144) 4 14 25 36 21 18 61 100 세\n'
            '거주지역 서울 (187) (186) 11 22 20 38 9 33 58 100\n'
            '\f[표 3] 정당지지도\n'
            '더불어민주당 국민의힘 조국혁신당 개혁신당 진보당 기타 지지하는 정당이 없다 모름/무응답 계\n'
            '▣ 전체 ▣ (1,000) (1,000) 30 28 4 2 1 1 32 2 100\n'
        )
        def fake_pdftotext(cmd, input, **kw):
            out = nbs_table.encode() if b'fake-table' in input else b'questionnaire only'
            return type('R', (), {'stdout': out})()
        with patch.object(sync.subprocess, 'run', side_effect=fake_pdftotext):
            lv, dem, qs = sync.nbs_primary_zip_table(
                buf.getvalue(), 1000, {'ages': [('18~29세', 145)], 'districts': [('서울', 187)]},
                'https://www.nesdc.go.kr/nbs')
        self.assertEqual(lv, (36, 56, 9))
        self.assertEqual(dem['ages'], [['18~29세', 145, 18, 61]])
        self.assertEqual(dem['districts'], [['서울', 187, 33, 58]])
        self.assertEqual([q[0] for q in qs], ['대통령 국정수행 평가 세부 응답', '정당 지지도'])

    def test_gallup_multi_pdf_and_rollup_filter(self):
        multi_html = (
            '<th>전체질문지 자료</th><td>'
            '<a href="javascript:void(0);" onclick="javascript:view(\'id1\', \'sn1\', \'B0000005\', \'k1\');">'
            '질문지_한국갤럽_2026년 12월 3주_정당지지도.pdf</a></td>'
            '<th>결과분석 자료</th><td>'
            '<a href="javascript:void(0);" onclick="javascript:view(\'id1\', \'sn2\', \'B0000005\', \'k1\');">'
            '결과분석_한국갤럽_2026년 12월 3주_정당지지도.pdf</a>'
            '<a href="javascript:void(0);" onclick="javascript:view(\'id1\', \'sn4\', \'B0000005\', \'k1\');">'
            '결과분석_한국갤럽_2026년 12월 3주_정당지지도_월간연간통합.pdf</a>'
            '<p>붙임자료는 24시간후에 공개됩니다.</p></td>'
        )
        seen_urls = []
        def fake_get(url, referer=None):
            seen_urls.append(url)
            return b'%PDF-1.4\nweekly'
        with patch.object(sync, 'get', side_effect=fake_get), \
             patch.object(sync.subprocess, 'run', return_value=type('R', (), {'stdout': b'weekly-table'})()):
            out = sync.result_pdf(sync.Page(multi_html), 'https://www.nesdc.go.kr/view')
        self.assertEqual(out, 'weekly-table')
        self.assertEqual(len(seen_urls), 1)
        self.assertIn('fileSn=sn2&', seen_urls[0])
        # Two non-rollup attachments remain ambiguous and must fail closed.
        dup_html = multi_html.replace('_월간연간통합.pdf', '_별첨2.pdf')
        with self.assertRaisesRegex(ValueError, 'result links: 2'):
            sync.result_pdf(sync.Page(dup_html), 'https://www.nesdc.go.kr/view')

        # Gallup primary listing must ignore annual/monthly rollup posts without issue numbers.
        rollup_listing = (
            '<span class="t02"><a href="" onclick="fn_viewContents(\'1680\'); return false;">'
            '한국갤럽 데일리 오피니언 2026년 월별·연간 통합 - 대통령 직무 수행 평가</a></span>'
            '<span class="t03">2026/12/24</span>'
        ).encode('cp949')
        info = dict(start='2026-12-21', end='2026-12-23', sample=1000, rate=12.0, margin=3.1,
                    scheduled=dt.datetime(2026, 12, 24, 10, 0, tzinfo=sync.KST))
        with patch.object(sync, 'get', return_value=rollup_listing):
            self.assertIsNone(sync.gallup_primary(info, dt.datetime(2026, 12, 24, 12, 0, tzinfo=sync.KST), {}))


class IndependentReleaseTests(unittest.TestCase):
    def test_separate_wave_requires_matching_originals_and_clears_old_sample(self):
        media = 'https://www.newsis.com/view/1'
        client = 'https://view.asiae.co.kr/article/123'
        agency = 'https://www.realmeter.net/report'
        links = [media, client, agency]
        parent = dict(id='realmeter-asiae-weekly-ars', release='2026-12-14', to='2026-12-11',
                      trend=[], relatedSurveys=[{'regNo':123}])
        polls = dict(revision=1, separatePolls=[parent])
        page = sync.Page('<meta property="article:published_time" content="2026-12-21T08:00:00+09:00">'
            '리얼미터 아시아경제 의뢰 12월 14~18일 전국 만 18세 이상 2,500명 무선 100% RDD ARS '
            '응답률 3.4% 표본오차 ±2.0%p 대통령 국정수행 긍정평가 30%, 부정평가 68%, 잘 모름 2%')
        with patch.object(sync, 'report_page', return_value=page):
            self.assertFalse(sync.sync_separate_weekly(polls, NOW, links[:2]))
            self.assertFalse(sync.sync_separate_weekly(polls, NOW, [agency]))
            self.assertEqual(polls['revision'], 1)
            self.assertTrue(sync.sync_separate_weekly(polls, NOW, links))
            self.assertEqual(parent['agencySources']['2026-12-21'], agency)
            self.assertEqual(parent['trend'][-1][-1], client)
            self.assertNotIn('relatedSurveys', parent)
            self.assertFalse(sync.sync_separate_weekly(polls, NOW, links))

    def test_party_survey_waits_for_its_own_week(self):
        parent = dict(id='realmeter-asiae-weekly-ars', agency='리얼미터', client='아시아경제',
                      population='전국 만 18세 이상', release='2026-12-14', **{'from':'2026-12-07','to':'2026-12-11'})
        polls = dict(revision=1, records=[], separatePolls=[parent])
        row = ('88','99','리얼미터','아시아경제','무선 ARS','무선 RDD')
        page = sync.Page('조사방법1 무선 ARS 100%')
        _, rel = sync.related_series_for(row, page, polls)
        info = dict(regNo=99, register=88, sample=1000, rate=3.4, margin=3.1,
                    start='2026-12-17', end='2026-12-18', scheduled=NOW-dt.timedelta(days=1))
        with patch.object(sync, 'read_realmeter_party', return_value=([['가',45],['나',47]],8)):
            def run():
                return sync.sync_related_survey(row, page, info, '', polls, NOW, parent, rel)
            self.assertEqual(run(), 'check-source')
            self.assertEqual(polls['revision'], 1)
            parent.update(release='2026-12-21', **{'from':'2026-12-14','to':'2026-12-18'})
            self.assertEqual(run(), 'new wave verified')
            self.assertEqual(parent['relatedSurveys'][0]['regNo'], 99)

    def test_no_new_registry_rows_still_checks_separate_source_and_restrictions(self):
        import json
        import tempfile
        from contextlib import chdir
        with tempfile.TemporaryDirectory() as temp, chdir(temp), patch.object(sync, 'scan', return_value=[]), \
             patch.object(sync, 'weekly_candidates', return_value=['candidate']), \
             patch.object(sync, 'restricted', side_effect=[True, False]), patch.object(sync, 'sync_separate_weekly') as run:
            sync.POLL_FILE.write_text(json.dumps(dict(revision=1, records=[])))
            with self.assertRaises(RuntimeError):
                sync.main()
            run.assert_not_called()
            sync.main()
            run.assert_called_once()


class MondayReleaseTests(unittest.TestCase):
    now = dt.datetime(2026, 12, 28, 11, 10, tzinfo=sync.KST)
    src = 'https://view.asiae.co.kr/article/123456'
    news = 'https://www.newsis.com/view/NISX20261228_123'
    client = ('입력 2026.12.28 06:00 아시아경제 의뢰 리얼미터 21일부터 24일까지 전국 18세 이상 2020명 '
              '무작위로 생성한 무선전화번호에 자동응답 ±2.2% 응답률 3.7% '
              '대통령의 국정수행 지지도는 지난주(12월 3주차) 주간집계보다 2.3%포인트 상승한 31.6%, '
              '부정평가는 2.4%포인트 내린 66.5%, 잘 모름은 1.9%. '
              '정당지지도 조사(23일부터 24일까지 전국 18세 이상 유권자 1015명 대상으로 '
              '무작위로 생성한 무선전화번호에 자동응답 ±3.1% 응답률은 3.9%)에 따르면 '
              '국민의힘 지지율은 지난주 조사보다 1.0%포인트 오른 45.7%, 민주당은 31.7%, '
              '조국혁신당 4.5% 진보당 0.9% 개혁신당 2.0% 기타 정당 2.0% 무당층 13.1%')
    syndicated = ('등록 2026.12.28 08:37:30 <img src="https://img1.newsis.com/2026/12/28/NISI20261228_123_web.jpg">'
                  '대통령 국정수행 평가 (자료=리얼미터 제공) 아시아경제 의뢰 21~24일 전국 18세 이상 2,020명 '
                  '대통령 국정수행 긍정평가는 31.6%. 부정평가는 지난주 68.9%에서 2.4%p 하락한 66.5%. '
                  '잘 모름은 1.9%. 무선(100%) 무작위 추출 임의번호 자동응답 ±2.2% 응답률 3.7%')

    def setUp(self):
        self.parent = dict(id='realmeter-asiae-weekly-ars', release='2026-12-21', to='2026-12-18',
                           agency='리얼미터', client='아시아경제', population='전국 만 18세 이상', trend=[])
        self.polls = dict(revision=1, records=[], separatePolls=[self.parent])
        self.row = ('19691','17425','리얼미터','아시아경제','무선 ARS','무선 RDD')
        self.info = dict(regNo=17425,register=19691,sample=1015,rate=3.9,margin=3.1,
                         start='2026-12-23',end='2026-12-24',scheduled=self.now.replace(hour=6,minute=0))
        self.addCleanup(sync.report_page.cache_clear)

    def test_independent_discovery(self):
        def get(url):
            link = self.src if 'asiae' in url else self.news
            return f'<item><title>대통령 지지율 [리얼미터]</title><link>{link}</link></item>'.encode()
        with patch.object(sync.Path,'exists',return_value=False), patch.object(sync,'get',side_effect=get):
            self.assertEqual(sync.weekly_candidates(self.polls,self.now),[self.src,self.news])
            self.assertEqual(sync.weekly_candidates(self.polls,self.now-dt.timedelta(days=7)),[])

    def test_flower_fallback_without_rss(self):
        section = '<a href="/BP?command=mobile_view&amp;num=455386">[여론조사꽃] 대통령 긍정</a>'
        body = ('2026-12-28 10:31:21 여론조사꽃 대통령 국정운영 긍정 평가 34.2%, 부정 평가 64.1%, '
                '모름·무응답 1.6%. 12월25일과 26일 전국 만 18세 이상 남녀 1002명 전화면접')
        old = dict(id='flower-cati',agency='여론조사꽃',client='여론조사꽃 자체조사',method='전화면접')
        info = dict(sample=1002,start='2026-12-25',end='2026-12-26',scheduled=self.now.replace(hour=10))
        with patch.object(sync,'get',side_effect=lambda u: (section if 'sub=' in u else body).encode()), \
             patch.object(sync,'extra_links',return_value=[]), \
             patch.object(sync.Path,'read_text',return_value='{"pollCandidates":[]}'):
            self.assertEqual(sync.early_result(old,info,self.now)[0],(34.2,64.1,1.6))
            self.assertIsNone(sync.early_result(dict(old,id='flower-ars',method='ARS'),info,self.now))
            self.assertIsNone(sync.early_result(old,dict(info,sample=1001),self.now))

    def publish(self, chart=True, body=None):
        sync.report_page.cache_clear()
        def fetch(url):
            return {self.src:self.client,self.news:body or self.syndicated}.get(url,'image').encode()
        with patch.object(sync,'get',side_effect=fetch), patch.object(sync,'chart_matches',return_value=chart):
            return sync.sync_separate_weekly(self.polls,self.now,[self.src,self.news])

    def test_unconfirmed_chart_and_conflict_wait(self):
        self.assertFalse(self.publish(False))
        self.assertFalse(self.publish(body=self.syndicated.replace('자료=리얼미터 제공','기사 자료')))
        self.assertFalse(self.publish(body=self.syndicated.replace('31.6%', '31.5%')))
        self.assertFalse(self.publish(body=self.syndicated.replace('잘 모름은 1.9%', '')))
        self.assertEqual(self.polls['revision'],1)

    def test_weekly_and_party_then_pdf(self):
        self.assertTrue(self.publish())
        self.assertEqual(self.parent['trend'][-1][2:4],[31.6,66.5])
        self.assertEqual(self.parent['sample'],2020)
        self.assertIsNone(sync.early_party(self.parent,dict(self.info,rate=3.7),self.now))
        self.assertIsNone(sync.early_party(self.parent,dict(self.info,sample=2020),self.now))
        page = sync.Page('조사방법1 무선 ARS 100%')
        def run(table):
            parent,rel=sync.related_series_for(self.row,page,self.polls)
            return sync.sync_related_survey(self.row,page,self.info,table,self.polls,self.now,parent,rel)
        self.assertEqual(run(None),'national-only')
        rel = self.parent['relatedSurveys'][0]
        self.assertEqual(rel['sample'],1015)
        self.assertEqual(rel['questions'][0][2][-1],['무당층',13.1])
        # Synthetic split for validating the aggregate, never used as live data.
        table = ('정당 지지도 더불어 국민의힘 조국 진보당 개혁신당 기타 없음 모름 무당층\n'
                 '전체 (1015)(1015) 31.7 45.7 4.5 0.9 2.0 2.0 11.1 2.0 13.1\n')
        with self.assertRaisesRegex(ValueError, 'totals differ'):
            run(table.replace('31.7','31.8').replace('45.7','45.6'))
        self.assertEqual(run(table),'verified details added')
        self.assertEqual(run(table),'verified current record')
        self.assertEqual(len(rel['questions'][0][2]),8)
        self.assertEqual(self.polls['revision'],4)

    def test_party_sunday_registration_monday_publication(self):
        self.assertTrue(self.publish())
        info = dict(self.info, scheduled=self.now.replace(day=27,hour=14,minute=0))
        page = sync.Page('조사방법1 무선 ARS 100%')
        def run(meta, table=None):
            parent,rel=sync.related_series_for(self.row,page,self.polls)
            return sync.sync_related_survey(self.row,page,meta,table,self.polls,self.now,parent,rel)
        self.assertEqual(run(dict(info,scheduled=self.now+dt.timedelta(minutes=1))),'check-release')
        self.assertEqual(run(dict(info,sample=2020)),'check-release')
        self.assertEqual(run(dict(info,scheduled=self.now.replace(day=26))),'older')
        with patch.object(sync,'report_page',return_value=sync.Page(
                '<meta name="pubdate" content="2026-12-27T15:00:00+09:00">'+self.client)):
            self.assertEqual(run(info),'check-release')
        table = ('정당 지지도 더불어 국민의힘 조국 진보당 개혁신당 기타 없음 모름 무당층\n'
                 '전체 (1015)(1015) 31.7 45.7 4.5 0.9 2.0 2.0 11.6 1.5 13.1\n')
        with self.assertRaisesRegex(ValueError, 'totals differ'):
            run(info, table.replace('31.7','31.8').replace('45.7','45.6'))
        self.assertNotIn('relatedSurveys',self.parent)
        self.assertEqual(run(info),'national-only')
        self.assertEqual(self.parent['relatedSurveys'][0]['release'],'2026-12-28')
        self.assertEqual(run(info, table),'verified details added')
        self.assertEqual(run(info, table),'verified current record')
        del self.parent['relatedSurveys']
        self.assertEqual(run(info, table),'new wave verified')
        self.assertEqual(self.parent['relatedSurveys'][0]['release'],'2026-12-28')
