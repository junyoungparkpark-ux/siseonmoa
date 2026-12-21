"""Read national NESDC registrations. Never infer publication from registration."""
import datetime as dt
import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from poll_history import REGISTRY, RegistryRows, iso_date, normalized

KST = dt.timezone(dt.timedelta(hours=9))
POLL_FILE = Path('polls.json')
HOSTS = {'www.nesdc.go.kr', 'www.gallup.co.kr'}
DATE = r'\d{4}-\d{2}-\d{2}'


def get(url):
    def trusted(u):
        return urlsplit(u).scheme == 'https' and urlsplit(u).netloc in HOSTS
    if not trusted(url):
        raise ValueError('origin')
    time.sleep(1)
    with urlopen(Request(url, headers={'User-Agent': 'SiseonMoa/1.0 (public poll verification)'}),
                 timeout=15) as response:
        if not trusted(response.url):
            raise ValueError('redirect')
        data = response.read(8_000_001)
        if len(data) > 8_000_000:
            raise ValueError('size')
        return data


class Page(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.hide = False
        self.parts = []
        self.links = []
        self.feed(body)
        self.close()
        self.text = re.sub(r'\s+', '', ''.join(self.parts))

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hide = True
        if not self.hide:
            for key, val in attrs:
                if val and key in ('href', 'src', 'onclick', 'data-url'):
                    self.links.append((len(self.parts), val))

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hide = False

    def handle_data(self, text):
        if not self.hide and text.strip():
            self.parts.append(text.strip())


def scan(now, days):
    cutoff = (now.date() - dt.timedelta(days=days)).isoformat()
    seen = set()
    for page in range(1, 13):
        url = REGISTRY + 'list.do?menuNo=200467'
        if page > 1:
            url += '&pageIndex=' + str(page)
        rows = RegistryRows()
        rows.feed(get(url).decode())
        if not rows.rows or all(row[0] in seen for row in rows.rows):
            raise ValueError('registry pagination or markup changed')
        for row in rows.rows:
            key, number, org, client, method, frame, title, day, area = row
            if not iso_date(day) or not number.isdecimal():
                raise ValueError('registry format')
            if key not in seen and day >= cutoff and area == '전국':
                yield row
            seen.add(key)
        if all(r[7] < cutoff for r in rows.rows):
            return
    raise ValueError('registry page limit')


def detail_url(key):
    return (REGISTRY + 'view.do?edate=&menuNo=200467&nttId=' + key +
            '&pageIndex=1&pdate=&pollGubuncd=&sdate=&searchCnd=&searchTime=&searchWrd=')


def field(pattern, text):
    match = re.search(pattern, text)
    if not match:
        raise ValueError(pattern[:32])
    return match[1]


def metadata(row, page):
    key, num, org, client, method, frame, title, day, area = row
    s = page.text.split('등록글번호')[-1]
    if not s.startswith(num + '여론조사명칭') or '조사지역전국조사일시' not in s:
        raise ValueError('registration mismatch')
    if normalized(org) not in normalized(s.split('조사기관명', 1)[-1].split('조사지역')[0]):
        raise ValueError('agency mismatch')
    if normalized(client) not in normalized(s.split('조사의뢰자', 1)[-1].split('조사기관명')[0]):
        raise ValueError('client mismatch')
    dates = re.findall(DATE, field('조사일시(.*?)조사일수', s))
    release = field(r'최초공표[·ㆍ∙]보도지정일시(' + DATE + r'\d{1,2}시\d{1,2}분)', s)
    when = dt.datetime.strptime(release[:10]+' '+release[10:], '%Y-%m-%d %H시%M분').replace(tzinfo=KST)
    sample = int(field(r'응답완료사례수\(I\)합계([\d,]+)', s).replace(',', ''))
    rate = float(field(r'전체응답률([\d.]+)%', s))
    margin = float(field(r'표본오차95%신뢰수준에±([\d.]+)%', s))
    if not dates or not dates[0] <= dates[-1] <= when.date().isoformat() or not sample:
        raise ValueError(f'sample/date {sample} {dates} {when}')
    return dict(register=int(key), regNo=int(num), sample=sample, rate=rate, margin=margin,
                start=dates[0], end=dates[-1], scheduled=when)


def main():
    now = dt.datetime.now(KST)
    rows = list(scan(now, 14))
    print('National registrations:', len(rows))
    checked = 0
    for row in rows[:6]:
        try:
            page = Page(get(detail_url(row[0])).decode())
            if row in rows[:5]:
                print(row[1], re.findall(r'조사일시.{0,95}|사례수\(I\)합계.{0,18}|글번호.{0,28}',page.text))
                print('Attachments', [re.sub(r'\d{6,}', 'ID', v)[:120] for i,v in page.links if '결과분석자료' in re.sub(r'\s+', '', ''.join(page.parts[max(0,i-10):i]))])
            info = metadata(row, page)
            checked += 1
            print(row[1], info['sample'], info['scheduled'], 'result pdf:',
                  '.pdf' in page.text.split('결과분석자료')[-1].lower())
            if checked < 5:
                print('Result link patterns:', [re.split(r'[?(]', v)[0][:70] for i, v in page.links
                      if '결과분석자료' in re.sub(r'\s+', '', ''.join(page.parts[max(0,i-6):i]))])
        except (ValueError, OSError) as error:
            print('Hold', row[1], str(error)[:65])
    try:
        g = Page(get('https://www.gallup.co.kr/gallupdb/report.asp').decode('cp949','replace'))
        print('Reports', [v[:80] for i,v in g.links if 'reportcontent' in v.lower() or '1677' in v][:5])
        g = Page(get('https://www.gallup.co.kr/gallupdb/reportContent.asp?seqNo=1677').decode('cp949','replace'))
        print('Report fields',re.findall('조사기간.{0,35}|조사일시.{0,35}|직무수행평가.{0,60}|의견유보.{0,20}',g.text)[:6])
        print('Tables', [v[:120] for i,v in g.links if '.pdf' in v.lower()][:4])
    except OSError as error:
        print(type(error).__name__)
    if not checked:
        raise RuntimeError('No matching registry details')


if __name__ == '__main__':
    main()
