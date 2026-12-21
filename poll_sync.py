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
        return urlsplit(u).scheme == 'https' and urlsplit(u).netloc in (HOSTS | MEDIA)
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
        self.published = []
        self.links = []
        self.feed(body)
        self.close()
        self.text = re.sub(r'\s+', '', ''.join(self.parts))

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hide = True
        if tag == 'meta':
            attr = dict(attrs)
            if attr.get('property', attr.get('name','')).lower() in {
                    'article:published_time','datepublished','pubdate','publishdate','og:article:published_time'}:
                self.published.append(attr.get('content',''))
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


def sample_groups(page, sample):
    """Keep actual counts from the first column only. Never use weighted counts."""
    tokens = [re.sub(r'\s+', '', v) for v in page.parts]
    groups = {}
    for label, start, end in [('ages','연령대별','지역별'),('districts','지역별','조사방법')]:
        try:
            first = next(i for i,s in enumerate(tokens) if '등록글번호' in s)
            a = tokens.index(start, first)
            b = tokens.index(end, a+1)
            cells = tokens[a+1:b]
            if not 3 <= len(cells) <= 75 or len(cells) % 3:
                continue
            labels = cells[::3]
            if len(set(labels)) != len(labels) or not all(re.fullmatch(
                    r'[가-힣0-9~∼·ㆍ∙/.,~\-]{1,40}', s) for s in labels):
                continue
            counts = [int(x.replace(',','')) for x in cells[1::3]]
            if sum(counts) == sample and min(counts) >= 0:
                groups[label] = list(zip(labels, counts))
        except (StopIteration, ValueError):
            continue
    return groups


def series_for(row, page, polls):
    org, client, mode, frame = map(normalized, row[2:6])
    org = {'한국갤럽조사연구소':'한국갤럽', '한국사회여론연구소':'한국사회여론연구소(ksoi)'}.get(org,org)
    def own(s):
        return s.removesuffix('자체조사').removesuffix('(ksoi)')
    if mode not in ('무선ars','무선전화면접') or '조사방법1'+mode+'100%' not in page.text.casefold():
        return None
    for old in polls['records']:
        if normalized(old['agency']) != org or own(normalized(old['client'])) != own(client):
            continue
        method = normalized(old['method'])
        if (('ars' in mode) == ('ars' in method) and '100%' in method
                and ('rdd' in frame) == ('rdd' in method)
                and ('가상번호' in frame) == ('가상번호' in method)):
            return old
    return None
def clear_for_release(info, page, now):
    text = page.text.split('등록글번호')[-1].split('목록')[0]
    if (info['scheduled'] > now or not has_result(page) or
            re.search(r'공표.{0,4}(?:금지|불가|제한)|위법결정|등록취소|공표중지', text)):
        return False
    if '정당자체' in text or not re.search(r'조사대상전국.{0,15}18세이상',text):
        return False
    return True


def restricted(now):
    # The two public lists are sorted by most recent decision. A recent decision
    # suspends auto-publication for review, even if the item is not a national poll.
    for name in ('list', 'partList'):
        page = Page(get('https://www.nesdc.go.kr/portal/content/qpis/'+name+'.do').decode())
        count = int(field(r'Total([0-9,]+)건', page.text).replace(',',''))
        if count:
            dates = re.findall(DATE, page.text.split('등록번호')[-1])
            if not dates or max(dates) >= (now.date()-dt.timedelta(days=28)).isoformat():
                return True
    return False


def coverage(old, info, levels):
    """Require independently published coverage of this exact national sample."""
    from urllib.parse import urlsplit
    candidates = json.loads(Path('news.json').read_text())['pollCandidates']
    agency = old['agency'].split('(')[0]
    day = info['scheduled'].date()
    def rank(item):
        return agency in item['title'].replace(' ', '')
    for item in sorted(candidates, key=rank, reverse=True)[:16]:
        link = item['url']
        if urlsplit(link).netloc not in MEDIA or not link.startswith('https://'):
            continue
        seen = dt.datetime.strptime(item['seendate'], '%Y%m%dT%H%M%SZ').replace(
            tzinfo=dt.timezone.utc).astimezone(KST)
        if seen.date() < day or seen.date() > day + dt.timedelta(days=1):
            continue
        try:
            article = Page(get(link).decode('utf-8','replace'))
        except (OSError, ValueError):
            continue
        if matches_report(article, old, info, levels):
            return link
    return None


MEDIA = {'www.yna.co.kr','www.newsis.com','www.news1.kr','www.kmib.co.kr',
         'www.donga.com','www.hani.co.kr','www.hankookilbo.com','www.fnnews.com',
         'www.edaily.co.kr','www.chosun.com','biz.chosun.com','www.khan.co.kr',
         'www.ytn.co.kr','www.pressian.com','www.seoul.co.kr','www.sedaily.com',
         'www.ohmynews.com','www.munhwa.com','www.segye.com','www.hankyung.com',
         'imnews.imbc.com','news.kbs.co.kr','biz.heraldcorp.com'}


def matches_report(article, old, info, levels):
    day = info['scheduled'].date()
    # Match dates in article metadata, not the site-wide current date.
    if not any(s.startswith(day.isoformat()) for s in article.published):
        return False
    if info['start'][:7] != info['end'][:7] or day.isoformat()[:7] != info['end'][:7]:
        return False
    start, end = int(info['start'][8:]), int(info['end'][8:])
    dates = rf'(?<!\d){start}(?:일)?(?:부터|[~∼~·ㆍ-])(?:같은달)?{end}일'
    sample = r'전국.{0,28}?(?<!\d)' + str(info['sample']) + r'명'
    def pct(number):
        return r'(?<![.\d])'+re.escape(f'{number:g}')+r'(?:\.0)?%(?![pP포])'
    for hit in re.finditer('대통령.{0,18}(?:직무|국정|지지율)',article.text):
        s = article.text[max(0,hit.start()-400):hit.end()+700].replace(',','')
        if normalized(old['agency'].split('(')[0]) not in normalized(s):
            continue
        if '자체' not in old['client'] and normalized(old['client']) not in normalized(s):
            continue
        mode = r'자동응답|ARS' if 'ARS' in old['method'] else '전화면접|전화조사원|전화인터뷰'
        if (re.search(mode,s,re.I) and re.search(dates,s) and re.search(sample,s)
                and re.search(r'(?:긍정|잘하고있|지지율).{0,40}?'+pct(levels[0]),s)
                and re.search(r'(?:부정|잘못하고있|잘하지못).{0,40}?'+pct(levels[1]),s)):
            return True
    return False
def publish(polls, old, info, now, levels, source, groups, questions):
    """Only roll forward a known series, never mix samples or carry old questions."""
    day = info['scheduled'].date().isoformat()
    if (day <= old['release'] or info['scheduled'] > now or info['end'] <= old['to']
            or not info['start'] <= info['end'] <= day or info['regNo'] <= old['regNo']):
        raise ValueError('not a new wave')
    for parent in polls['records'] + polls.get('separatePolls', []):
        for item in [parent, *parent.get('relatedSurveys', [])]:
            if item.get('regNo') == info['regNo'] or item.get('register') == info['register']:
                raise ValueError('registration already in use')
    yes, no, unknown = levels
    if not valid_levels(levels):
        raise ValueError('national percentages')
    record = {k:old[k] for k in ('id','agency','client','method','population')}
    record.update({k:info[k] for k in ('regNo','register','sample','rate','margin')})
    record.update({'from':info['start'], 'to':info['end'], 'release':day, 'unsure':unknown,
                   'reviewStatus':'reviewed', 'reviewedOn':now.date().isoformat(),
                   'questions':questions, 'breakdownURL':detail_url(str(info['register']))})
    if abs(sum(levels)-100) > .300001:
        record['roundedPercentages'] = True
    label = info['start'][5:].replace('-','.') + '~' + (
        info['end'][8:] if info['start'][:7] == info['end'][:7] else info['end'][5:].replace('-','.'))
    record['trend'] = old['trend'][-15:] + [[day, label, yes, no, source]]
    for key, labels in [('ages','ageLabels'),('districts','districtLabels')]:
        values = groups.get(key, [])
        record[key] = [list(row[1:]) for row in values]
        if values:
            record[labels] = [row[0] for row in values]
    polls['records'][polls['records'].index(old)] = record
    polls['revision'] += 1


def valid_levels(levels):
    return (len(levels) == 3 and all(0 <= v <= 100 for v in levels)
            and sum(levels[:2]) <= 100.2
            and abs(sum(levels)-100) <= (1 if all(type(v) is int for v in levels) else .300001))


def main():
    now = dt.datetime.now(KST)
    polls = json.loads(POLL_FILE.read_text())
    print("Restricted:", restricted(now))
    for row in scan(now, 14):
        old = next((r for r in polls['records'] if r['regNo']==int(row[1])), None)
        if not old:
            continue
        url = detail_url(row[0])
        try:
            page = Page(get(url).decode())
            info = metadata(row, page)
            print('Schema',old['id'],row[4],bool(series_for(row,page,polls)),clear_for_release(info,page,now),list(sample_groups(page,info['sample'])))
            if not clear_for_release(info,page,now):
                continue
            pdf = result_pdf(page,url)
            hit = False
            for sheet in pdf.split('\f'):
                lines = [' '.join(l.split()) for l in sheet.splitlines() if l.strip()]
                for i,l in enumerate(lines):
                    numbers = re.findall(r'\d+(?:\.\d+)?',l.replace(',',''))
                    if len(numbers)>3 and str(old['sample']) in numbers and all(n in list(map(float,numbers)) for n in old['trend'][-1][2:4]):
                        print('Layout',(' / '.join(lines[max(0,i-6):i]))[-200:],l[:100],lines[i+1:i+2][0][:80] if i+1<len(lines) else '')
                        hit = True
                        break
                if hit:
                    break
            if not hit:
                print('No match', [l.strip()[:80] for l in pdf.splitlines() if str(old['sample']) in l.replace(',','') and len(re.findall(r'\d+',l))>=6][:2])
        except (OSError,ValueError) as exc:
            print('Hold',row[1],type(exc).__name__,str(exc)[:40])


if __name__ == '__main__':
    main()
