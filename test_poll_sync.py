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
