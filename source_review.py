"""Collect public transcript links and cross-check housing tables for editorial review.
Only derived figures and source metadata are retained. Never publish draft views.
"""
import datetime as dt
import hashlib
import html
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urljoin
from urllib.request import Request, urlopen

KST=dt.timezone(dt.timedelta(hours=9))
OUTPUT=Path('source-review.json')
WEEKLY='https://www.stock-tracker.co.kr/macro/housing'
KBS='https://news.kbs.co.kr'
MBC='https://imnews.imbc.com'


def fetch(url):
    time.sleep(.4)
    with urlopen(Request(url,headers={'User-Agent':'SiseonMoa/1.0 (public source checks)'}),timeout=7) as r:
        if urlsplit(r.url).scheme!='https' or urlsplit(r.url).hostname!=urlsplit(url).hostname:
            raise ValueError('redirect')
        return r.read(3000000).decode('utf8','replace')


def plain(s):
    s=re.sub(r'(?si)<(script|style|noscript)\b.*?</\1>', ' ', s)
    return ' '.join(html.unescape(re.sub('<[^>]*>', ' ', s)).split())


def rate(match):
    return float(match.replace(' ','').replace('▼','-').replace('▲',''))


def weekly(districts):
    raw=fetch(WEEKLY)
    visible=plain(raw)
    stamp=re.search(r'(\d{4}\.\d\d\.\d\d) 조사 \(',visible)[1]
    day=dt.date.fromisoformat(stamp.replace('.','-'))
    if day.weekday()!=0 or '한국부동산원' not in visible:
        raise ValueError('unexpected reference date')
    pct=r'([▲▼]?\s*\d+\.\d+) %'
    city=rate(re.search(r'서울 아파트 매매 · 이번 주 '+pct,visible)[1])
    table=plain(re.search('(?si)<table.*?</table>',raw)[0])
    if '이번 주 전주 1개월 1년' not in table:
        raise ValueError('layout')
    rows=re.findall(r'([가-힣]+구) \d+ '+pct+' '+pct,table)
    first={name:rate(a) for name,a,b in rows}
    if len(rows)!=25 or set(first)!=set(districts):
        raise ValueError('districts')
    second_url=f'https://dnpq.net/{day}-apartment-prices/'
    blocks=[plain(t) for t in re.findall('(?si)<table.*?</table>',fetch(second_url))]
    label=f'{day.month}월 {day.day}일'
    sales=[t for t in blocks if '서울 25개 자치구' in t and label+' 기준' in t and '매매가격 전세가격' in t]
    overall=[t for t in blocks if label in t and '지역 매매가격 전세가격' in t and '수도권' in t]
    if len(sales)>1 or len(overall)>1:
        raise ValueError('ambiguous weekly tables')
    if not sales or not overall:
        # The secondary site sometimes omits captions. Verify all figures against
        # the dated original PDF, never infer columns from an unlabelled table.
        return verify_reb(day,city,first)
    sales,overall=sales[0],overall[0]
    amounts=re.findall(r'([가-힣]+구) ([-+\d.]+)% [-+\d.]+%',sales)
    previous,current=map(float,re.search(r'서울 ([-+\d.]+)% ([-+\d.]+)%',overall).groups())
    if len(amounts)!=25 or first!={k:float(v) for k,v in amounts} or city!=current:
        raise ValueError('weekly disagreement')
    return dict(date=str(day),rate=city,previous=previous,districts=first,sources=[WEEKLY,second_url])


def verify_reb(day, city, districts):
    from housing_sync import fetch_reb_weekly, SEOUL_GUS
    report, url = fetch_reb_weekly()
    if report['surveyDate'] != day.isoformat() or day > dt.datetime.now(KST).date():
        raise ValueError('REB date mismatch')
    previous, current = report['sido']['sale']['서울']['weeks'][-2:]
    official = {name: report['metro']['sale']['seoul_gu'][name]['weeks'][-1] for name in SEOUL_GUS}
    if official != districts or current != city:
        raise ValueError('weekly disagreement')
    return dict(date=str(day), rate=city, previous=previous, districts=districts, sources=[WEEKLY,url])


def find_kbs(day):
    d=day.strftime('%Y%m%d')
    q=urlencode(dict(currentPageNo=1,rowsPerPage=48,exceptPhotoYn='Y',broadCode='0073',
                     datetimeBegin=d+'000000',datetimeEnd=d+'235959',needReporterInfo='Y',
                     orderBy='broadDate_desc,broadOrder_asc'))
    rows=json.loads(fetch(KBS+'/api/getNewsList?'+q))['data']
    return [KBS+'/news/pc/view/view.do?ncd='+r['newsCode'] for r in rows
            if r.get('broadDate')==d and r.get('broadCode')=='0073' and re.fullmatch(r'\d+',r['newsCode'])]


def find_mbc(day):
    url=f'{MBC}/replay/{day:%Y}/nw1400/{day:%Y%m%d}_36970.html'
    links=[]
    for _,path,body in re.findall(r"""(?is)<a\b[^>]*?\shref\s*=\s*(["'])(.*?)\1[^>]*>(.*?)</a>""",fetch(url)):
        target=urljoin(url,html.unescape(path))
        if ('맞수다' in plain(body) and
                re.fullmatch(r'https://imnews\.imbc\.com/replay/\d{4}/nw1400/article/\d+_\d+\.html',target)):
            links.append(target)
    return list(dict.fromkeys(links))


def speakers(raw):
    text=plain(raw)
    marks=re.compile(r'(?:[◎▼▶▷◀◁◆◇]\s*([가-힣]{2,4})\s*[:>]|\[([가-힣]{2,4})\])')
    labels=[(m[1] or m[2],m.start()) for m in marks.finditer(text)]
    intro=re.search(r'(?:대담|출연)\s*:\s*(.{1,240})',text)
    if not intro:
        return [],None
    people=sorted({n for n,_ in labels if n in intro[1].split('https')[0].split('<')[0]
                   and n not in ('진행','진행자','기자','앵커','출연','대담','맞수다','사회자')})
    if len(people)<2:
        return people,None
    start,end=labels[0][1],labels[-1][1]
    return people,hashlib.sha256(text[start:end+120].encode()).hexdigest()[:24]


def review(today):
    result={'broadcasts':[],'missing':[]}
    published={}
    panels=json.loads(Path('panels.json').read_text())
    for r in panels:
        day=dt.date.fromisoformat(r['date'])
        if 0<=(today-day).days<4:
            published.setdefault(r['transcript'],set()).update(p['name'] for p in r['speakers'])
    links={}
    allowed=(r'https://(?:imnews\.imbc\.com/replay/\d{4}/nw1400/article/\d+_\d+\.html'
             r'|news\.kbs\.co\.kr/news/(?:pc|mobile)/view/view\.do\?ncd=\d+'
             r'|ichannela\.com/news/detail/(?:amp/)?\d{12}\.do'
             r'|www\.ytn\.co\.kr/_ln/0101_\d{18}(?:_\d{3})?'
             r'|m\.ytn\.co\.kr/news_view\.php\?key=\d{18}&s_mcd=0101'
             r'|www\.cbs\.co\.kr/board/view/cbs_P000263_[A-Za-z0-9_]+\?no=\d+)')
    for item in panels:
        if item['transcript'] in published and re.fullmatch(allowed,item['transcript']):
            links[item['transcript']]=item['date']
    for offset in range(4):
        day=today-dt.timedelta(days=offset)
        if day.weekday()>=5:
            continue
        for locate in (find_mbc,find_kbs):
            try:
                found=locate(day)
                if not found:
                    result['missing'].append([str(day),locate.__name__,'not-listed'])
                    continue
                links.update({url:str(day) for url in found})
            except Exception as e:
                result['missing'].append([str(day),locate.__name__,type(e).__name__])
    for item in json.loads(Path('news.json').read_text())['articles']:
        url=item['url']
        if (url not in links and re.fullmatch(allowed,url)
                and re.search('맞수다|사사건건|정치시그널|뉴스와이드|인터뷰 전문|일요진단|3색 정치토크|뉴스특보|YTN 24',item['title'])):
            day=(dt.datetime.strptime(item['seendate'],'%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc).astimezone(KST)).date()
            if 0<=(today-day).days<4:
                links[url]=str(day)
    for url,d in sorted(links.items())[:40]:
        row=dict(day=d,url=url,listed=url in published)
        try:
            raw=fetch(url)
            names,digest=speakers(raw)
            if digest and d in raw:
                row.update(speakers=names,fingerprint=digest)
                row['check']='compare' if not published.get(url,set()).issubset(names) else 'listed' if url in published else 'new'
            else:
                row['check']='inspect'
        except Exception as e:
            row['check']='unavailable'
        result['broadcasts'].append(row)
    return result


def main():
    today=dt.datetime.now(KST).date()
    result=review(today)
    seoul=json.loads(Path('markets.json').read_text())['seoul']
    try:
        item=weekly(seoul['districts'])
        item['check']='matches' if all(item[k]==seoul[k] for k in ('date','rate','previous','districts')) else 'official-review'
        result['seoul']=item
    except Exception as e:
        result['seoul']={'check':'official-review','error':type(e).__name__}
        if str(e) in ('weekly disagreement','REB date mismatch','ambiguous weekly tables','districts','layout','unexpected reference date'):
            result['seoul']['reason']=str(e)
    print('Housing',result['seoul']['check'],'broadcast links',len(result['broadcasts']),'missing listings',result['missing'])
    OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    main()
