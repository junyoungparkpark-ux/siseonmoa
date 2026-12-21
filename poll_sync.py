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


def get(url, referer=None):
    def trusted(u):
        return urlsplit(u).scheme == 'https' and urlsplit(u).netloc in HOSTS
    if not trusted(url):
        raise ValueError('origin')
    time.sleep(1)
    with urlopen(Request(url, headers={**({"Referer": referer} if referer else {}), 'User-Agent': 'SiseonMoa/1.0 (public poll verification)'}),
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
    sample = int(field(r'응답완료사례수\(I\)합계([\d,]+)전체합계', s).replace(',', ''))
    rate = float(field(r'전체응답률([\d.]+)%', s))
    margin = float(field(r'표본오차95%신뢰수준에±([\d.]+)%', s))
    if not dates or not dates[0] <= dates[-1] <= when.date().isoformat() or not sample:
        raise ValueError(f'sample/date {sample} {dates} {when}')
    return dict(register=int(key), regNo=int(num), sample=sample, rate=rate, margin=margin,
                start=dates[0], end=dates[-1], scheduled=when)


def has_result(page):
    if '결과분석자료' not in page.text:
        return False
    result = page.text.split('결과분석자료', 1)[1].split('붙임자료')[0]
    return bool(re.search(r'\.(pdf|xlsx?|hwp)\b', result, re.I) or '.pdf' in result.lower())


def result_pdf(page, referer):
    import subprocess
    # Only the visible results attachment, never the questionnaire.
    links = []
    for i, call in page.links:
        before = re.sub(r'\s+', '', ''.join(page.parts[:i]))
        if '결과분석자료' not in before or not call.startswith('javascript:view('):
            continue
        args = re.findall(r"'([%A-Za-z0-9_+=/.-]+)'", call)
        if len(args) == 4 and args[2] == 'B0000005':
            links.append('https://www.nesdc.go.kr/portal/cmm/fms/FileDown.do?' +
                         '&'.join(k+'='+v for k, v in zip(('atchFileId','fileSn','bbsId','bbsKey'), args)))
    if len(links) != 1:
        raise ValueError(f'result links: {len(links)}')
    data = get(links[0], referer)
    if not data.startswith(b'%PDF-'):
        raise ValueError('non-PDF attachment')
    return subprocess.run(['pdftotext','-layout','-f','1','-l','90','-','-'],input=data,
                          capture_output=True, timeout=25, check=True).stdout.decode()


def main():
    now = dt.datetime.now(KST)
    rows = list(scan(now, 14))
    print('National registrations:', len(rows))
    checked = 0
    for row in rows[:16]:
        try:
            url = detail_url(row[0])
            page = Page(get(url).decode())
            info = metadata(row, page)
            checked += 1
            print(row[1], info['sample'], 'result:', has_result(page), flush=True)
            if not has_result(page) or info['scheduled'] > now:
                continue
            table = result_pdf(page, url)
            print('PDF chars:',len(table))
            for sheet in table.split('\f'):
                if re.search('대통령|국정수행|국정 수행', sheet) and re.search('잘함|잘하고|긍정',sheet):
                    lines = [l.strip() for l in sheet.splitlines() if l.strip()]
                    print('Header', [l[:115] for l in lines if re.search('긍정|잘함|잘하고|부정|모름|유보',l)][:3])
                    print('Total', [l[:150] for l in lines if re.search(r'전\s*체|합\s*계|전\s*국',l) and len(re.findall(r'\d+',l))>=4][:1])
                    break
        except (ValueError, OSError) as error:
            print('Hold', row[1], type(error).__name__, str(error)[:45])
    if not checked:
        raise RuntimeError('No matching registry details')


if __name__ == '__main__':
    main()
