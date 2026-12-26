"""Verify closing levels from two public feeds. No account, keys or model required."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import json
import time
import sys

# Wait past auctions and delayed quotes. On early closes the same conservative
# cutoff applies. Never guess a trading day from the weekday alone.
MARKETS = {
    '다우존스': ('.DJI', '^DJI', 'America/New_York', 1600),
    '나스닥 종합': ('.IXIC', '^IXIC', 'America/New_York', 1600),
    'S&P 500': ('.INX', '^GSPC', 'America/New_York', 1600),
    '코스피': ('KOSPI', '^KS11', 'Asia/Seoul', 1530),
    '코스닥': ('KOSDAQ', '^KQ11', 'Asia/Seoul', 1530),
    '닛케이 225': ('.N225', '^N225', 'Asia/Tokyo', 1530),
    '상하이 종합': ('.SSEC', '000001.SS', 'Asia/Shanghai', 1500),
    '홍콩 항셍': ('.HSI', '^HSI', 'Asia/Hong_Kong', 1600),
    '독일 DAX': ('.GDAXI', '^GDAXI', 'Europe/Berlin', 1730),
    '영국 FTSE 100': ('.FTSE', '^FTSE', 'Europe/London', 1630),
}
US = tuple(MARKETS)[:3]
FILE = Path('markets.json')


def read(url):
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; SiseonMoa/1.0)'})
    with urlopen(req, timeout=12) as response:
        if not response.url.startswith('https://'):
            raise ValueError('insecure redirect')
        return json.loads(response.read(150000))


def feeds(name):
    n, y, zone, _ = MARKETS[name]
    host = 'm.stock.naver.com/api' if zone == 'Asia/Seoul' else 'api.stock.naver.com'
    nav = read(f'https://{host}/index/{n}/price?pageSize=6&page=1')
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{quote(y)}?interval=1d&range=5d'
    yahoo = read(url)['chart']['result'][0]['meta']
    return nav, yahoo


def money(value):
    return Decimal(str(value).replace(',', '')).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)


def early_close_confirmed(quoted, today, meta):
    """Accept official half-day closes once regular close time has passed."""
    reg_end = ((meta.get('currentTradingPeriod') or {}).get('regular') or {}).get('end')
    if isinstance(reg_end, (int, float)):
        official = datetime.fromtimestamp(reg_end, today.tzinfo)
        if official.date() == quoted.date() and quoted >= official - timedelta(minutes=5):
            return True
    return today.date() > quoted.date() and quoted.hour >= 12


def verify(name, nav, meta, now):
    n,y,zone,close = MARKETS[name]
    if meta['symbol'] != y or meta['instrumentType'] != 'INDEX' or meta['exchangeTimezoneName'] != zone:
        raise ValueError('wrong index')
    today = now.astimezone(ZoneInfo(zone))
    quoted = datetime.fromtimestamp(meta['regularMarketTime'],today.tzinfo)
    day = quoted.date().isoformat()
    cutoff = quoted.replace(hour=close//100,minute=close%100,second=0,microsecond=0)
    if (quoted.weekday() >= 5 or today < cutoff+timedelta(minutes=20) or quoted > today
            or (quoted < cutoff and not early_close_confirmed(quoted, today, meta))
            or today-quoted > timedelta(days=7)):
        raise ValueError('awaiting confirmed close')
    first, prior = nav[:2]
    if (first['localTradedAt'][:10] != day or prior['localTradedAt'][:10] >= day or
            (zone!='Asia/Seoul' and first['worldIndexSymbol'] != n)):
        raise ValueError('different dates or symbols')
    value,previous = money(first['closePrice']),money(prior['closePrice'])
    rate = money(first['fluctuationsRatio'])
    if not (0 < value < 10000000 and previous>0 and abs(rate)<100):
        raise ValueError('invalid range')
    if (money(meta['regularMarketPrice']) != value or
            abs(Decimal(str(meta['regularMarketChangePercent']))-rate) > Decimal('0.011') or
            abs(money((value/previous-1)*100)-rate)>Decimal('0.01') or
            abs(value-previous-money(first['compareToPreviousClosePrice']))>Decimal('0.01')):
        raise ValueError('disagreement on close or return')
    return day,float(value),float(rate)


def result_link(name):
    symbol, _, zone, _ = MARKETS[name]
    base = 'domestic' if zone=='Asia/Seoul' else 'worldstock'
    return f'https://m.stock.naver.com/{base}/index/{symbol}/total'


def apply(data, verified):
    if ([i[0] for i in data['us']['indices']+data['world']] != list(MARKETS)
            or len(data['us']['indices'])!=3):
        raise ValueError('unexpected market schema')
    if all(n in verified for n in US):
        dates = {verified[n][0] for n in US}
        if len(dates)==1 and min(dates)>data['us']['date']:
            rows = [[n,*verified[n][1:]] for n in US]
            rates=[r[2] for r in rows]
            move='동반 상승' if min(rates)>0 else '동반 하락' if max(rates)<0 else '혼조' if min(rates)<0<max(rates) else '보합권 마감'
            desc = ' · '.join(f'{name} {rate:+.2f}%' for name,_,rate in rows)
            data['us'] = dict(date=min(dates), indices=rows,
                headline=f'뉴욕증시 {move}, S&P 500 {rates[-1]:+.2f}%',
                brief=f'전 거래일 대비 {desc}. 나스닥 종합지수는 {rows[1][1]:,.2f}로 마감했다.',
                sources=[[provider+' '+name,url] for name in US for provider,url in
                         [('네이버 증권',result_link(name)),('Yahoo Finance','https://finance.yahoo.com/quote/'+quote(MARKETS[name][1])+'/history/')]])
    for row in data['world']:
        name=row[0]
        if name in verified and verified[name][0]>row[3]:
            day,price,rate=verified[name]
            row[1:] = [price,rate,day,result_link(name)]


def expected_close_day(local, close):
    """Return the most recent weekday whose confirmed close should already be available."""
    scheduled = local.replace(hour=close // 100, minute=close % 100, second=0, microsecond=0)
    day = local.date()
    if local.weekday() < 5 and local >= scheduled + timedelta(minutes=20):
        return day
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def is_exchange_holiday(nav, meta, zone, recorded_day, local_now):
    """Return True when both independent providers agree no newer session occurred."""
    try:
        tz = ZoneInfo(zone)
        yahoo_day = datetime.fromtimestamp(meta['regularMarketTime'], tz).date().isoformat()
        naver_day = nav[0]['localTradedAt'][:10]
        rec = datetime.fromisoformat(recorded_day).date()
        return (yahoo_day == naver_day == recorded_day
                and timedelta(0) <= (local_now.date() - rec) <= timedelta(days=6))
    except (KeyError, IndexError, TypeError, ValueError, OSError):
        return False


def main():
    data = json.loads(FILE.read_text())
    before=json.dumps(data)
    now=datetime.now(timezone.utc)
    dates={name:data['us']['date'] for name in US}
    dates.update({row[0]:row[3] for row in data['world']})
    verified={}
    fetched={}
    failed=set()
    for name,(_,_,zone,close) in MARKETS.items():
        local=now.astimezone(ZoneInfo(zone))
        expected=expected_close_day(local, close).isoformat()
        # During regular collection, fetch any market behind its most recent expected close.
        if '--check' not in sys.argv and dates[name]>=expected:
            continue
        nav = meta = None
        try:
            nav,meta=feeds(name)
            fetched[name]=(nav,meta)
            verified[name]=verify(name,nav,meta,now)
            print('verified',name,verified[name])
        except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as err:
            print('hold',name,type(err).__name__,str(err)[:85])
            failed.add(name)
        time.sleep(.45)
    apply(data,verified)
    after_dates={name:data['us']['date'] for name in US}
    after_dates.update({row[0]:row[3] for row in data['world']})
    pending=[]
    for name,(_,_,zone,close) in MARKETS.items():
        local=now.astimezone(ZoneInfo(zone))
        expected=expected_close_day(local, close).isoformat()
        if after_dates[name]>=expected:
            continue
        pair=fetched.get(name)
        if pair and is_exchange_holiday(pair[0],pair[1],zone,after_dates[name],local):
            print('holiday/closed',name,after_dates[name],'expected',expected)
            continue
        if name in failed or name in verified:
            pending.append(name)
    if json.dumps(data)!=before and '--check' not in sys.argv:
        FILE.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    if pending:
        print('::warning::Market data pending: '+', '.join(pending))
        Path('.market-pending').write_text(', '.join(pending))
    if '--check' in sys.argv and not verified:
        raise RuntimeError('No independently verified closes')


if __name__=='__main__':
    main()
