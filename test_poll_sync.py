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
        pages = [listing(3, '서울', '2026-12-19'), listing(2, '전국', '2026-12-17'),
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
        with patch.object(sync,'coverage',return_value=None):
            with self.assertRaises(ValueError):
                sync.sync_record(*args,old)
        self.assertEqual(polls,before)
        with patch.object(sync,'coverage',return_value='https://www.yna.co.kr/b'):
            self.assertEqual(sync.sync_record(*args,old),'new wave verified')
        self.assertEqual(sync.sync_record(*args,polls['records'][0]),'verified current record')
        self.assertEqual(polls['revision'],before['revision']+1)
        self.assertEqual(polls['separatePolls'],before['separatePolls'])
        self.assertEqual(len(polls['records'][0]['questions']),1)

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
