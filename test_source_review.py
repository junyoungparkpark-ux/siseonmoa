import datetime as dt
import unittest
from unittest.mock import patch
import housing_sync as hs
import source_review as source
from test_housing_sync import SAMPLE_REB_PDF


class ReviewTests(unittest.TestCase):
    def test_dated_official_fallback_needs_complete_agreement(self):
        day = dt.date(2026, 12, 21)
        report = hs.parse_reb_weekly_pdf(SAMPLE_REB_PDF, str(day))
        districts = {g: x['weeks'][-1] for g,x in report['metro']['sale']['seoul_gu'].items()}
        city = report['sido']['sale']['서울']['weeks'][-1]
        url = hs.REB_INFO_URL+'123'
        with patch.object(hs, 'fetch_reb_weekly', return_value=(report,url)):
            self.assertEqual(source.verify_reb(day,city,districts)['sources'],[source.WEEKLY,url])
            for args in [(day,city+1,districts),(day,city,dict(districts,중구=98)),
                         (day,city,{}),(day-dt.timedelta(days=7),city,districts)]:
                with self.assertRaises(ValueError):
                    source.verify_reb(*args)

    def test_mbc_relative_and_duplicate_links(self):
        path = '/replay/2026/nw1400/article/123_456.html'
        html = ''.join(f'<a class="news" href="{u}">[맞수다] 제목</a>'
                       for u in [path,source.MBC+path,'https://example.org'+path,path+'?a=1'])
        with patch.object(source,'fetch',return_value=html):
            self.assertEqual(source.find_mbc(dt.date(2026,12,21)),[source.MBC+path])

    def test_exclude_non_speaker_labels(self):
        names,_ = source.speakers('출연: 홍길동 김철수 [맞수다] [진행자] [홍길동] A [김철수] B')
        self.assertEqual(names,['김철수','홍길동'])
