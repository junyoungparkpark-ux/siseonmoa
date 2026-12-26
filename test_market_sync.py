from datetime import datetime, timezone
from pathlib import Path
import json
import unittest
import market_sync as m


class MarketTest(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,21,23,tzinfo=timezone.utc)
        self.nav=[dict(localTradedAt='2026-12-21',worldIndexSymbol='.DJI',
                       closePrice='49,799.83',fluctuationsRatio='0.45',compareToPreviousClosePrice='225.20'),
                  dict(localTradedAt='2026-12-18',closePrice='49,574.63')]
        self.meta=dict(symbol='^DJI',instrumentType='INDEX',exchangeTimezoneName='America/New_York',
                       regularMarketPrice=49799.83,regularMarketTime=self.now.timestamp()-3600,
                       regularMarketChangePercent=.454)

    def test_prices(self):
        self.assertEqual(m.verify(m.US[0],self.nav,self.meta,self.now),('2026-12-21',49799.83,.45))
        for change in [dict(regularMarketPrice=49799.95),dict(regularMarketChangePercent=-.45),
                       dict(symbol='^NDX'),dict(regularMarketTime=self.now.timestamp()-3*3600)]:
            with self.assertRaises(ValueError):
                m.verify(m.US[0],self.nav,self.meta|change,self.now)
        self.nav[0]['localTradedAt']='2026-12-18'
        with self.assertRaises(ValueError):
            m.verify(m.US[0],self.nav,self.meta,self.now)

    def test_updates(self):
        data=json.loads(Path('markets.json').read_text())
        data['us']['date']='2026-12-18'
        data['world'][0][3]='2026-12-18'
        saved=json.dumps(data['housing'])
        updates={n:('2026-12-21',100.,1.) for n in m.US}
        updates['코스피']=('2026-12-21',5290.34,2.72)
        m.apply(data,updates|{m.US[2]:('2026-12-18',99.,0.)})
        self.assertEqual(data['us']['date'],'2026-12-18')
        self.assertEqual(data['world'][0][3],'2026-12-21')
        m.apply(data,updates)
        self.assertEqual(data['us']['date'],'2026-12-21')
        snap=json.dumps(data)
        m.apply(data,updates|{'코스피':('2026-12-17',99.,0.)})
        self.assertEqual(json.dumps(data),snap)
        self.assertEqual(json.dumps(data['housing']),saved)

    def test_expected_close_day(self):
        from zoneinfo import ZoneInfo
        berlin = ZoneInfo('Europe/Berlin')
        # Before Wednesday close (02:57 local), Tuesday close is still expected so a missed DAX close retries.
        wed_early = datetime(2026, 12, 23, 2, 57, tzinfo=berlin)
        self.assertEqual(m.expected_close_day(wed_early, 1730).isoformat(), '2026-12-22')
        # After Wednesday close + 20m (17:50 local), Wednesday close is expected.
        wed_after = datetime(2026, 12, 23, 17, 50, tzinfo=berlin)
        self.assertEqual(m.expected_close_day(wed_after, 1730).isoformat(), '2026-12-23')
        # On Sunday or Monday morning, Friday close is expected.
        sun = datetime(2026, 12, 27, 10, 0, tzinfo=berlin)
        mon_early = datetime(2026, 12, 28, 9, 0, tzinfo=berlin)
        self.assertEqual(m.expected_close_day(sun, 1730).isoformat(), '2026-12-25')
        self.assertEqual(m.expected_close_day(mon_early, 1730).isoformat(), '2026-12-25')

    def test_early_close_and_exchange_holiday(self):
        from zoneinfo import ZoneInfo
        ny = ZoneInfo('America/New_York')
        # Christmas Eve early close at 13:00 ET, checked after regular close cutoff (18:00 ET)
        eve_close = datetime(2026, 12, 24, 13, 2, tzinfo=ny)
        eve_check = datetime(2026, 12, 24, 18, 0, tzinfo=ny)
        nav = [dict(localTradedAt='2026-12-24', worldIndexSymbol='.DJI',
                    closePrice='50,200.00', fluctuationsRatio='0.19', compareToPreviousClosePrice='93.54'),
               dict(localTradedAt='2026-12-23', closePrice='50,106.46')]
        meta = dict(symbol='^DJI', instrumentType='INDEX', exchangeTimezoneName='America/New_York',
                    regularMarketPrice=50200.0, regularMarketTime=eve_close.timestamp(),
                    regularMarketChangePercent=0.187,
                    currentTradingPeriod={'regular': {'end': int(datetime(2026, 12, 24, 13, 0, tzinfo=ny).timestamp())}})
        self.assertEqual(m.verify(m.US[0], nav, meta, eve_check), ('2026-12-24', 50200.0, 0.19))
        # A quote before a known session end cannot become a close the next day.
        for check in (eve_check, datetime(2026, 12, 25, 18, tzinfo=ny)):
            with self.assertRaises(ValueError):
                m.verify(m.US[0], nav, meta | {'regularMarketTime': eve_close.timestamp()-180}, check)
        # Next-day holiday check (Christmas Dec 25 18:00 ET): early close also verifies without currentTradingPeriod,
        # and holiday check confirms Dec 25 had no newer session.
        xmas_check = datetime(2026, 12, 25, 18, 0, tzinfo=ny)
        meta_no_period = {k: v for k, v in meta.items() if k != 'currentTradingPeriod'}
        self.assertEqual(m.verify(m.US[0], nav, meta_no_period, xmas_check), ('2026-12-24', 50200.0, 0.19))
        self.assertTrue(m.is_exchange_holiday(nav, meta_no_period, 'America/New_York', '2026-12-24', xmas_check))
        self.assertFalse(m.is_exchange_holiday(nav, meta_no_period, 'America/New_York', '2026-12-23', xmas_check))
