"""Read national NESDC registrations. Never infer publication from registration."""
import datetime as dt
import json
import os
import subprocess
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from poll_history import REGISTRY, RegistryRows, iso_date, normalized

KST = dt.timezone(dt.timedelta(hours=9))
POLL_FILE = Path('polls.json')
HOSTS = {'www.nesdc.go.kr'}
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
            if (attr.get('property') or attr.get('name') or '').lower() in {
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
    if (not dates or any(not iso_date(d) for d in dates) or dates != sorted(dates)
            or dates[-1] > when.date().isoformat() or sample <= 0 or not 0 < rate <= 100
            or not 0 < margin <= 100):
        raise ValueError(f'sample/date {sample} {dates} {when}')
    return dict(register=int(key), regNo=int(num), sample=sample, rate=rate, margin=margin,
                start=dates[0], end=dates[-1], scheduled=when)


def has_result(page):
    if '결과분석자료' not in page.text:
        return False
    result = page.text.split('결과분석자료', 1)[1].split('붙임자료')[0]
    return bool(re.search(r'\.(pdf|xlsx?|hwp)\b', result, re.I) or '.pdf' in result.lower())


def result_pdf(page, referer):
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
    candidates = json.loads(Path('news.json').read_text())['pollCandidates']
    agency = old['agency'].split('(')[0]
    day = info['scheduled'].date()
    def rank(item):
        return agency in item['title'].replace(' ', '')
    # Attachments often appear 24–48 hours later, after headlines roll off the live feed.
    archive = Path('archive.json')
    if archive.exists():
        candidates += [item for item in json.loads(archive.read_text())['articles']
                       if rank(item) or re.search('지지율|직무평가|국정수행',item['title'])]
    attempted = set()
    for item in sorted(candidates, key=rank, reverse=True):
        link = item['url']
        if urlsplit(link).netloc not in MEDIA or not link.startswith('https://'):
            continue
        seen = dt.datetime.strptime(item['seendate'], '%Y%m%dT%H%M%SZ').replace(
            tzinfo=dt.timezone.utc).astimezone(KST)
        if seen.date() < day or seen.date() > day + dt.timedelta(days=1):
            continue
        if link in attempted:
            continue
        if len(attempted) >= 10:
            break
        attempted.add(link)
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
    def released(stamp):
        try:
            when = dt.datetime.fromisoformat(stamp)
        except (TypeError,ValueError):
            return False
        if not when.tzinfo:
            when = when.replace(tzinfo=KST)
        return when.astimezone(KST).date() == day and when >= info['scheduled']
    if not any(released(s) for s in article.published):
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




def parse_numbers(line):
    line = re.sub(r'(?<=\d),(?=\d{3}\b)', '', line)
    if re.search(r'(^|\s)[–—-](\s|$)|[<>≤≥]|-\d', line):
        return []
    return [float(v) if '.' in v else int(v) for v in re.findall(r'\d+(?:\.\d+)?',line)]


def unpack(series, nums, count):
    if not nums or nums[0] != count:
        return None
    if series in ('kir-newscj-ars','every') and len(nums)==9:
        n,w,y,b,a,c,d,e,u = nums
    elif series == 'jowon' and len(nums)==10:
        n,a,c,d,e,u,y,b,u2,w = nums
        if u != u2:
            return None
    elif series in ('mediatomato-newstomato-ars','researchwell-newdaily-ars') and len(nums)==9:
        n,w,a,c,d,e,u,y,b = nums
    elif series in ('flower-ars','flower-cati') and len(nums)==9:
        n,a,c,d,e,y,b,u,w = nums
    elif series == 'fair' and len(nums)==9:
        n,w,y,b,u,a,c,d,e = nums
    elif series == 'gallup' and len(nums)==7:
        n,w,y,b,u,left,right = nums
        if valid_levels((y,b,u)) and abs(left+right-u)<=1:
            return (y,b,u),None
        return None
    else:
        return None
    if not all(0 <= v <= 100 for v in (a,c,d,e)) or not valid_levels((y,b,u)) or abs(a+c-y)>.11001 or abs(d+e-b)>.11001:
        return None
    return (y,b,u),(a,c,d,e,u)


def extract_groups(lines, series, groups):
    out = {}
    for kind, entries in groups.items():
        rows = []
        for label, count in entries:
            pattern = re.sub(r'[^가-힣0-9]', '', label)
            matches = set()
            for line in lines:
                pieces = re.split(r'\s+(?=\(?\d[\d,]*\)?\s)',line.strip(),maxsplit=1)
                if len(pieces)!=2 or not re.sub(r'[^가-힣0-9]', '',pieces[0]).endswith(pattern):
                    continue
                got = unpack(series,parse_numbers(pieces[1]),count)
                if got:
                    matches.add(got[0][:2])
            rows.append([label,count, *next(iter(matches))] if len(matches)==1 else [label,count])
        out[kind] = rows
    return out


def read_table(series, table, sample, groups):
    matches = {}
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        for i,line in enumerate(lines):
            match = re.search(r'(?:전\s*체|합\s*계)\s*▣?\s*[(]?([\d,]+)',line)
            if not match or match[1].replace(',','') != str(sample):
                continue
            header = re.sub(r'[\s\u200b\ufeff]+', '', ''.join(lines[max(i-14,0):i]))
            if not re.search(r'대통령(?:의|이|에대한)?(?:국정|직무|국가운영)|국정(?:수행|운영)(?:에대한)?평가|대통령.{0,8}일을잘',header):
                continue
            if not ('잘하' in header or '잘함' in header) or not ('모르' in header or '모름' in header):
                continue
            if '조사' not in header or '가중' not in header:
                continue
            if series == 'gallup' and not ('의견' in header and '유보' in header):
                continue
            if series.startswith('flower-') and not re.search('ⓐ[+＋]ⓑⓒ[+＋]ⓓ',header):
                continue
            text = line[match.start(1):]
            result = unpack(series, parse_numbers(text), sample)
            if result:
                matches[result] = lines[i+1:]
    if len(matches) != 1:
        raise ValueError('ambiguous or unsupported national table')
    (levels, detail), rows = next(iter(matches.items()))
    return levels, detail, extract_groups(rows,series,groups)


def sync_record(row, page, info, table, polls, now, old):
    levels, detail, groups = read_table(old['id'], table, info['sample'], sample_groups(page,info['sample']))
    same = info['regNo'] == old['regNo']
    url = detail_url(row[0])
    questions = []
    if detail:
        options = ['매우 잘함','잘하는 편','잘못하는 편','매우 잘못함','모름·무응답']
        questions.append(['대통령 국정수행 평가 세부 응답', url, [list(x) for x in zip(options,detail)]])
    if same:
        if (info['register'] != old['register'] or info['sample'] != old['sample'] or
                info['start'] != old['from'] or info['end'] != old['to'] or
                info['scheduled'].date().isoformat() != old['release'] or
                any(old[k] != info[k] for k in ['rate','margin']) or
                list(levels) != [*old['trend'][-1][2:4],old['unsure']]):
            raise ValueError('review required: published data differs')
        prior = [q for q in old['questions'] if re.search('대통령.*(직무|국정).*세부', q[0])]
        if questions and prior and prior[0][2] != questions[0][2]:
            raise ValueError('review required: response breakdown differs')
        if questions and not prior:
            old['questions'].extend(questions)
            old['reviewedOn'] = now.date().isoformat()
            polls['revision'] += 1
            return 'verified details added'
        return 'verified current record'
    source = coverage(old,info,levels)
    if not source:
        raise ValueError('awaiting matching publication')
    publish(polls,old,info,now,levels,source,groups,questions)
    return 'new wave verified'


def describe_layout(table, sample):
    """On a manual/check run, show public header tokens and aggregate figures only."""
    for sheet in table.split('\f'):
        lines = [' '.join(s.split()) for s in sheet.splitlines() if s.strip()]
        for i, s in enumerate(lines):
            if not re.search(r'전\s*체|합\s*계',s) or str(sample) not in s.replace(',',''):
                continue
            hdr = ' '.join(lines[max(0,i-10):i])
            tokens = re.findall(r'국정|대통령|정당|지지|탄핵|법관|개정|조사|가중|[ⓐ-ⓩ①-⑳+＋]|잘|못|모름|모르|긍정|부정|무응답|찬성|반대|없다|없음|[가-힣]{1,6}당',hdr)
            print('Layout',tokens[-45:], 'total', re.sub(r'[^전 체합계▣()0-9%.,-]','',s)[:155])
            if '대통령' in tokens or '국정' in tokens:
                for sub in lines[i+1:i+22]:
                    print('Group', re.sub(r'[^가-힣 0-9(),.%~-]','',sub)[:140])
            break


def main():
    now = dt.datetime.now(KST)
    polls = json.loads(POLL_FILE.read_text())
    revision = polls['revision']
    trigger = os.environ.get('TRIGGER','')
    audit = not trigger or trigger == '35 18 * * *'
    quick = trigger.startswith('5,')
    days = 14 if audit else 3 if quick else 7
    rows = list(scan(now, days))
    print('National registrations:', len(rows), 'window:', days)
    known = {str(p['regNo']) for p in polls['records']}
    path = Path('poll-review.json')
    previous = json.loads(path.read_text()) if path.exists() else {}
    queue = {} if audit else previous.copy()
    jobs = []
    for row in rows:
        key, num = row[:2]
        if not audit and num in known:
            continue
        if quick and previous.get(num,{}).get('register') == int(key):
            continue  # the hourly pass rechecks pending releases and corrections
        jobs.append(row)
    if not jobs:
        print('No changes.')
        return
    if restricted(now):
        raise RuntimeError('Check recent disclosure restrictions before publication')
    checked = 0
    for row in jobs:
        key, num = row[:2]
        url = detail_url(key)
        status = 'check-source'
        try:
            page = Page(get(url).decode())
            info = metadata(row, page)
            checked += 1
            old = series_for(row, page, polls)
            if not old:
                status = 'separate-or-other'
            elif info['regNo'] < old['regNo']:
                status = 'older'
            elif not clear_for_release(info, page, now):
                status = 'check-release'
            else:
                table = result_pdf(page,url)
                if not trigger and old["id"].startswith("flower-") and info["regNo"] >= old["regNo"]:
                    describe_layout(table, info["sample"])
                status = sync_record(row,page,info,table,polls,now,old)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print('Hold', num, type(exc).__name__, str(exc)[:60])
        print(num, status)
        queue[num] = {'register':int(key),'registered':row[7],'status':status}
    if not checked:
        raise RuntimeError('Registry details unavailable')
    if polls['revision'] != revision:
        polls['revision'] = revision + 1
        POLL_FILE.write_text(json.dumps(polls,ensure_ascii=False,indent=2)+'\n')
        print('New revision:', polls['revision'])
    if queue != previous:
        path.write_text(json.dumps(queue,ensure_ascii=False,sort_keys=True,indent=2)+'\n')


if __name__ == '__main__':
    main()
