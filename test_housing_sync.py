import unittest
import housing_sync as hs


SAMPLE_REB_PDF = """
- 1 -
보 도 자 료
배포일시 2026. 12. 24(목)
전국주택가격동향조사 : 2026년 12월 3주 주간 아파트가격 동향
□ 한국부동산원이 2026년 12월 3주(12.21일 기준) 전국 주간 아파트가격 동향을 조사한 결과
- 3 -
ㅇ [서울 : -0.10% → -0.11%]
- 시장 관망 분위기가 유지되는 가운데 일부 선호단지는 상승했으며, 구축 및 주요 단지에서 하락 거래 발생하는 등 서울 전체 하락
- (강북 14개구 : 0.02%) 성동구(-0.10%)는 옥수·행당동 위주로 하락
- (강남 11개구 : -0.22%) 송파구(-0.73%)는 잠실·신천동 대단지 위주로 하락
ㅇ [인천 : -0.01% → -0.01%]
- 검단구(0.09%) 상승
ㅇ [경기 : 0.07% → 0.08%]
- 화성 동탄구(0.27%)는 목·산척동 준신축 위주로 상승
 주간 아파트 전세가격 동향
ㅇ [서울 : 0.06% → 0.03%]
- 역세권, 대단지 중심으로 상승 계약 체결되며 서울 전체 상승
- (강북 14개구 : 0.06%) 노원구(0.13%) 상승
- (강남 11개구 : 0.01%) 강남구(0.32%) 상승
ㅇ [인천 : 0.06% → 0.06%]
붙임 1 : 주간 아파트 시도별 통계표
붙임 2 : 주간 아파트 수도권 통계표
붙임 3 : 주간 아파트 4대광역시 통계표
붙임 4 : 주간 아파트 매매·전세가격지수 변동률 그래프
붙임 1 주간 아파트 시도별 통계표
□ 매매가격지수 변동률
‘25년 ‘26년 11.16 11.23 11.30 12.7 12.14 12.21
전 국 0.94 3.46 0.06 0.05 0.03 0.02 0.00 0.00
수도권 3.17 6.91 0.12 0.10 0.08 0.04 0.01 0.01
지 방 -1.16 0.24 0.00 0.00 -0.01 -0.01 -0.02 -0.02
서 울 8.48 8.64 0.03 0.01 -0.01 -0.05 -0.10 -0.11
경 기 1.27 7.51 0.21 0.17 0.15 0.10 0.07 0.08
인 천 -0.67 0.70 0.00 0.02 -0.02 -0.02 -0.01 -0.01
□ 전세가격지수 변동률
‘25년 ‘26년 11.16 11.23 11.30 12.7 12.14 12.21
전 국 1.23 4.90 0.08 0.09 0.07 0.07 0.05 0.05
수도권 2.16 7.96 0.14 0.14 0.12 0.12 0.09 0.09
지 방 0.34 2.03 0.03 0.03 0.03 0.02 0.02 0.03
서 울 3.54 9.88 0.14 0.14 0.09 0.10 0.06 0.03
경 기 1.86 7.60 0.16 0.16 0.14 0.15 0.12 0.12
인 천 0.27 5.26 0.06 0.08 0.06 0.09 0.06 0.06
붙임 2 주간 아파트 수도권 통계표
□ 매매가격지수 변동률
도심권 9.36 7.93 0.06 0.02 0.01 0.00 -0.03 -0.04
종로 4.53 11.61 0.13 0.12 0.08 0.05 0.07 0.02
중 7.13 12.36 0.15 0.03 0.02 0.04 -0.04 -0.01
용산 12.87 3.78 -0.02 -0.03 -0.02 -0.04 -0.08 -0.09
성동 18.72 7.91 -0.04 -0.01 -0.05 -0.06 -0.07 -0.10
광진 12.02 8.97 0.04 -0.01 0.00 0.00 -0.04 -0.07
동대문 4.23 14.08 0.15 0.20 0.17 0.03 0.02 0.06
중랑 0.76 13.10 0.32 0.18 0.20 0.11 0.06 0.05
성북 3.43 18.57 0.34 0.33 0.20 0.05 0.04 0.07
강북 0.98 12.86 0.13 0.23 0.12 0.08 0.03 0.06
도봉 0.85 12.12 0.24 0.12 0.14 0.18 0.08 0.12
노원 1.92 14.18 0.13 0.27 0.21 0.20 0.09 0.06
서 은평 2.52 10.12 0.10 0.06 0.09 0.05 0.01 0.02
울 서대문 4.72 15.72 0.24 0.25 0.16 0.11 0.04 0.04
마포 14.00 9.75 0.04 0.02 -0.01 -0.04 -0.06 -0.05
양천 12.85 7.47 0.01 0.00 0.03 0.03 0.01 -0.01
강서 4.92 14.14 0.20 0.15 0.14 0.04 0.02 0.01
구로 3.52 14.36 0.18 0.13 0.14 0.09 0.08 0.05
금천 1.21 10.03 0.29 0.16 0.19 0.10 0.02 0.05
영등포 10.67 11.13 0.01 -0.01 0.00 0.00 0.00 -0.04
동작 10.62 6.85 -0.01 -0.01 -0.04 -0.07 -0.08 -0.14
관악 3.99 13.75 0.14 0.13 0.10 0.10 0.07 0.00
서초 13.79 -2.17 -0.31 -0.30 -0.28 -0.23 -0.27 -0.31
강남 13.36 -4.48 -0.30 -0.34 -0.35 -0.38 -0.45 -0.46
송파 20.52 0.18 -0.42 -0.50 -0.57 -0.58 -0.76 -0.73
강동 12.30 6.39 -0.01 -0.03 -0.05 -0.09 -0.13 -0.15
과천 20.11 2.35 0.21 0.21 0.00 -0.02 -0.08 -0.10
경 성남 분당 18.72 17.97 0.13 0.19 0.16 -0.02 0.01 0.00
기 화성 동탄 - 24.90 0.35 0.50 0.38 0.19 0.19 0.27
□ 전세가격지수 변동률
서울
종로 1.35 9.47 0.13 0.08 0.08 0.05 0.03 0.01
중 2.04 8.52 0.06 0.12 0.08 0.11 0.13 0.09
용산 4.35 5.83 0.01 0.01 -0.04 0.00 -0.01 -0.08
성동 2.61 11.62 -0.02 0.10 -0.10 -0.08 -0.05 -0.03
광진 4.73 10.39 0.06 0.12 0.08 0.11 0.08 -0.03
동대문 1.46 11.24 0.18 0.10 0.11 0.09 0.05 0.05
중랑 1.15 10.14 0.16 0.15 0.11 0.07 0.13 0.10
성북 2.16 17.62 0.39 0.27 0.24 0.20 0.06 0.10
강북 1.54 12.75 0.30 0.04 0.19 0.05 0.02 -0.01
도봉 2.30 13.73 0.23 0.20 0.23 0.30 0.12 0.09
노원 2.70 16.84 0.21 0.40 0.13 0.22 0.23 0.13
은평 1.58 8.06 0.09 0.12 0.04 0.03 0.06 0.08
서대문 1.85 10.17 0.15 0.14 0.12 0.10 0.06 0.03
마포 2.35 9.39 0.11 0.16 0.15 0.19 0.14 0.09
양천 4.69 7.45 0.15 0.11 0.10 0.11 0.09 0.03
강서 4.25 8.73 0.10 0.17 0.10 0.07 0.02 0.02
구로 1.92 10.18 0.16 0.09 0.07 0.17 0.09 0.04
금천 1.51 12.69 0.33 0.29 0.21 0.23 0.23 0.19
영등포 4.77 9.24 0.09 0.04 0.03 0.02 0.00 -0.04
동작 4.41 6.92 0.01 0.00 -0.04 -0.06 -0.06 -0.17
관악 2.08 10.00 0.08 0.07 0.12 0.19 0.09 0.10
서초 3.60 3.30 0.01 -0.02 0.00 -0.11 -0.04 -0.03
강남 2.45 3.78 0.22 0.14 0.14 0.13 0.11 0.32
송파 8.88 10.42 0.09 0.08 0.03 0.14 0.01 -0.11
강동 8.00 9.47 0.08 0.09 0.05 0.01 -0.13 -0.19
경기
과천 8.52 -1.11 0.28 0.31 0.31 0.40 0.40 0.40
성남 분당 5.50 8.15 0.27 0.12 0.02 0.16 0.04 0.06
화성 동탄 - 17.78 0.31 0.42 0.37 0.24 0.26 0.18
붙임 3 주간 아파트 4대광역시 통계표
부산 -0.03 -0.04 0.03 0.04
"""


class HousingSyncTest(unittest.TestCase):
    def test_reb_list_and_detail_parsers(self):
        list_html = (
            '<a href="javascript:" data-id="118864" class="nttInfoBtn">주간아파트가격동향(20261214기준)</a>'
            '<a href="javascript:" data-id="119030" class="nttInfoBtn">주간아파트가격동향(20261221기준)</a>'
        )
        self.assertEqual(hs.parse_reb_list_html(list_html), ('119030', '2026-12-21'))
        detail_html = (
            '<tr><th scope="row">등록일</th><td colspan="3">2026.12.24.</td></tr>'
            "RAONKUPLOAD.AddUploadedFile('1', 'a.hwpx', '', '100', 'f05e5fdcc04ed2251ddda9feb641d74f', uploadID);"
            "RAONKUPLOAD.AddUploadedFile('2', 'a.pdf', '', '200', 'a88ab879c430a963abc96555d7836510', uploadID);"
        )
        self.assertEqual(
            hs.parse_reb_detail_html(detail_html),
            ('a88ab879c430a963abc96555d7836510', '2026-12-24'),
        )

    def test_reb_pdf_parsing_and_tier_partition(self):
        reb = hs.parse_reb_weekly_pdf(SAMPLE_REB_PDF, '2026-12-21')
        self.assertEqual(reb['released'], '2026-12-24')
        self.assertEqual(reb['weekLabels'], ['11.16', '11.23', '11.30', '12.7', '12.14', '12.21'])
        self.assertEqual(reb['sido']['sale']['서울']['weeks'], [0.03, 0.01, -0.01, -0.05, -0.1, -0.11])
        self.assertEqual(reb['metro']['sale']['gyeonggi']['화성 동탄']['ytd'], 24.9)
        self.assertIsNone(reb['metro']['sale']['gyeonggi']['화성 동탄']['prevYtd'])

        city = hs.build_eight_tuple(
            reb['sido']['sale']['서울'], reb['sido']['lease']['서울'], '2026-12-21'
        )
        self.assertEqual(city, [-0.11, -0.1, -0.27, 8.64, 0.03, 0.06, 0.28, 9.88])

        tiers, metro = hs.build_tier_and_metro_analytics(reb)
        self.assertEqual(len(tiers), 5)
        # Verify all 25 Seoul districts are partitioned cleanly with zero duplicates
        covered = [g for t in tiers for g in t['districts']]
        self.assertEqual(len(covered), 25)
        self.assertEqual(set(covered), set(hs.SEOUL_GUS))
        self.assertEqual(tiers[0]['saleWeek'], -0.4)
        self.assertEqual(tiers[-1]['saleWeek'], 0.06)
        self.assertTrue(any(m['name'] == '화성 동탄구' and m['saleWeek'] == 0.27 for m in metro))

        headline, brief = hs.build_seoul_headline_and_brief(reb)
        self.assertIn('4주째 하락', headline)
        self.assertIn('송파구', brief)
        self.assertIn('한국부동산원', brief)

    def test_ytd_is_not_an_estimated_annual_rate(self):
        entry = dict(weeks=[.2]*6, ytd=.2)
        self.assertEqual(hs.build_eight_tuple(entry, entry, '2027-01-04')[3], .2)
        with self.assertRaises(ValueError):
            hs.build_eight_tuple(entry, dict(entry, ytd=None), '2027-01-04')
        reb = hs.parse_reb_weekly_pdf(SAMPLE_REB_PDF, '2026-12-21')
        _, metro = hs.build_tier_and_metro_analytics(reb)
        self.assertEqual(metro[0]['leaseYtd'],9.88)
        self.assertNotEqual(metro[0]['leaseWeek'],metro[0]['leaseYtd'])

    def test_monthly_outage_preserves_snapshot_and_balance_date(self):
        import json, tempfile
        from pathlib import Path
        from unittest.mock import patch, Mock
        data = json.loads(Path('markets.json').read_text())
        old = data['housing']['weekly']
        old['date'] = data['seoul']['date'] = '2026-12-14'
        old['balanceDate'] = '2026-12-14'
        with tempfile.TemporaryDirectory() as d, patch.object(hs,'MARKETS_FILE',Path(d)/'markets.json'), \
             patch.object(hs,'fetch_bytes',side_effect=[b'', b'', b'{"docViewId":"ok"}', b'%PDF-', b'', OSError(), OSError()]), \
             patch.object(hs,'parse_reb_list_html',return_value=('100','2026-12-21')), \
             patch.object(hs,'parse_reb_detail_html',return_value=('key','2026-12-24')), \
             patch.object(hs.subprocess,'run',return_value=Mock(stdout=SAMPLE_REB_PDF.encode())):
            hs.MARKETS_FILE.write_text(json.dumps(data))
            self.assertTrue(hs.sync_housing())
            h=json.loads(hs.MARKETS_FILE.read_text())['housing']
            self.assertEqual(h['weekly']['date'],'2026-12-21')
            self.assertEqual(h['weekly']['balanceDate'],'2026-12-14')
            self.assertEqual(h['analytics']['macro'],data['housing']['analytics']['macro'])

    def test_k9gle_and_reticker_parsers(self):
        html = (
            '<div class="answer"><strong>2026년 11월~2026년 12월</strong> 서울특별시 아파트 신고가는 '
            '<b>1,333건</b>입니다.</div>'
            '<a href="/region/a">노원구 169건</a><a href="/region/b">강남구 15건</a>'
            '<table><tbody>'
            '<tr><td>2026.12.23</td><td><a href="/apt/103/a">관악산휴먼시아2단지</a>'
            '<small>서울 관악구 신림동</small></td><td>84.97㎡(25.7평) · 14층</td>'
            '<td class="r">7억 3,500만원</td><td class="r"><b>8억 5,000만원</b><small>신고가</small></td>'
            '<td class="r c-up">▲15.6%</td></tr></tbody></table>'
        )
        parsed = hs.parse_k9gle_seoul_html(html, 'high')
        self.assertEqual(parsed['count'], 1333)
        self.assertEqual(parsed['byGu']['노원구'], 169)
        self.assertEqual(parsed['deals'][0][0], '2026-12-23')
        self.assertEqual(parsed['deals'][0][5], 73500)
        self.assertEqual(parsed['deals'][0][6], 85000)
        alternate = html.replace('class="answer"', 'class="summary"').replace('노원구 169건', '노원구 <span>169</span>건')
        alternate = alternate.replace('<b>1,333건</b>', '<em>1,333</em> 건').replace('><td>', '>\n<td>')
        self.assertEqual(hs.parse_k9gle_seoul_html(alternate, 'high'), parsed)
        with self.assertRaises(ValueError):
            hs.parse_k9gle_seoul_html(html, 'drop')
        with self.assertRaises(ValueError):
            hs.parse_k9gle_seoul_html(html.split('<table>')[0], 'high')

        rt = (
            '<dt>매매수급지수</dt><dd><span class="num up">100.8</span></dd>'
            '<dt>전세수급지수</dt><dd><span class="num up">110.6</span></dd>'
            '<p>한국부동산원 「주간 아파트 가격동향」(2026년 12월 21일 주)</p>'
        )
        self.assertEqual(hs.parse_reticker_weekly_balance(rt, '2026-12-21'), (100.8, 110.6))
        self.assertIsNone(hs.parse_reticker_weekly_balance(rt, '2026-12-28'))

    def test_khmi_v006_wolse_vs_jeonse_disambiguation(self):
        periods = ['2026-10', '2026-11']
        base_metrics = [
            {'var': v, 'scope': 'sido', 'column': v, 'periods': periods, 'series': {'서울': [100.0, 101.0]}}
            for v in ('V002', 'V026', 'V003', 'V007', 'V031', 'V032', 'V037')
        ] + [
            {'var': 'V043', 'scope': 'nation', 'column': 'V043', 'periods': periods, 'series': {'전국': [3.25, 3.25]}},
            {'var': 'V056', 'scope': 'nation', 'column': 'V056', 'periods': periods, 'series': {'전국': [4.85, 4.98]}},
            {'var': 'V061', 'scope': 'nation', 'column': 'V061', 'periods': periods, 'series': {'서울 권역': [122.0, 104.0]}},
            {'var': 'V006', 'scope': 'sido', 'column': 'V006_국토부실거래_아파트전월세_월세(보증부포함)_건', 'periods': periods, 'series': {'서울': [8500, 8980]}},
            {'var': 'V006', 'scope': 'sido', 'column': 'V006_국토부실거래_아파트전월세_전세_건', 'periods': periods, 'series': {'서울': [8200, 8158]}},
            {'var': 'V006', 'scope': 'sido', 'column': 'V006_국토부실거래_아파트전월세_전체_건', 'periods': periods, 'series': {'서울': [16700, 17138]}},
        ]
        parsed = hs.parse_khmi_bundle({'metrics': base_metrics})
        self.assertEqual(parsed['V006_wolse']['2026-11'], 8980.0)
        self.assertEqual(parsed['V006_jeonse']['2026-11'], 8158.0)
        self.assertEqual(parsed['V006_total']['2026-11'], 17138.0)


if __name__ == '__main__':
    unittest.main()
