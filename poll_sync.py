"""Read national NESDC registrations. Never infer publication from registration."""
import datetime as dt
import poll_support as support
from functools import lru_cache
from html import unescape
import io
import json
import os
import subprocess
import re
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit, urljoin
from urllib.request import Request, urlopen

from poll_history import REGISTRY, RegistryRows, iso_date, normalized

KST = dt.timezone(dt.timedelta(hours=9))
POLL_FILE = Path('polls.json')
REALMETER = {'www.realmeter.net', 'realmeter.net'}
ASIAE = {'view.asiae.co.kr', 'www.asiae.co.kr', 'm.asiae.co.kr', 'asiae.co.kr'}
NEWSIS = {'www.newsis.com', 'nwww.newsis.com', 'm.newsis.com', 'files.newsis.com'}
HOSTS = {'www.nesdc.go.kr', 'img1.newsis.com'} | REALMETER | ASIAE | NEWSIS
DATE = r'\d{4}-\d{2}-\d{2}'


def get(url, referer=None, data=None):
    def trusted(u):
        parsed = urlsplit(u)
        if parsed.scheme == 'http' and parsed.netloc == 'nbsurvey.kr':
            return (parsed.path in ('', '/', '/files', '/wp-admin/admin-ajax.php')
                    or bool(re.fullmatch(r'/archives/\d+/?', parsed.path)))
        return parsed.scheme == 'https' and (
            parsed.netloc in (HOSTS | MEDIA)
            or (parsed.netloc in ('ksoi.org','www.ksoi.org') and parsed.path.rstrip('/') == '/83')
            or (parsed.netloc == 'www.gallup.co.kr' and parsed.path.startswith(('/gallupdb/', '/dir/GallupKoreaDaily/')))
            or (parsed.netloc == 'cdn.imweb.me' and re.fullmatch(
                r'/upload/S202011108c86bad3f4936/[a-zA-Z0-9]+\.pdf', parsed.path)))
    if not trusted(url):
        raise ValueError('origin')
    last = None
    # Do not let one optional RSS timeout consume the publication window.
    feed = url in POLL_FEEDS or any(url == link for link, _ in WEEKLY_FEEDS)
    optional = urlsplit(url).netloc in MEDIA | REALMETER | ASIAE | NEWSIS
    attempts = 1 if feed or optional else 3
    for attempt in range(attempts):
        time.sleep(1 if attempt == 0 else (3, 6, 10)[attempt - 1])
        try:
            headers = {'User-Agent': 'SiseonMoa/1.0 (public poll verification)'}
            if url.startswith(REGISTRY):
                headers['Cache-Control'] = 'no-cache'
            if referer:
                headers['Referer'] = referer
            if data is not None:
                headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=UTF-8'
            with urlopen(Request(url, data=data, headers=headers), timeout=7 if feed or optional else 15) as response:
                if not trusted(response.url):
                    raise ValueError('redirect')
                origin = urlsplit(url).netloc
                for group in (REALMETER, ASIAE, NEWSIS, {'img1.newsis.com'}):
                    if origin in group and urlsplit(response.url).netloc not in group:
                        raise ValueError('source changed on redirect')
                body = response.read(8_000_001)
                if len(body) > 8_000_000:
                    raise ValueError('size')
                return body
        except HTTPError as exc:
            if exc.code < 500 or attempt == attempts - 1:
                raise
            last = exc
        except OSError as exc:
            if attempt == attempts - 1:
                raise
            last = exc
    raise last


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


def registry_page(page, seen, explicit=False):
    url = REGISTRY + 'list.do?menuNo=200467'
    if page > 1 or explicit:
        url += '&pageIndex=' + str(page)
    def parse(html):
        parser = RegistryRows()
        parser.feed(html)
        return parser.rows
    def valid(html):
        return any(row[0] not in seen for row in parse(html))
    rows = parse(support.readable(get, url, valid))
    if not rows or all(r[0] in seen for r in rows):
        raise ValueError('registry pagination or markup changed')
    if any(not iso_date(r[7]) or not r[1].isdecimal() for r in rows):
        raise ValueError('registry format')
    return rows


def registry_front():
    # The default and explicit first pages can be cached at different times.
    # Consult both. An ambiguous mapping must never lead to a release.
    found, keys = {}, {}
    for explicit in (False, True):
        try:
            rows = registry_page(1, set(), explicit)
        except (OSError, ValueError) as exc:
            print('::warning::Registry index unavailable:', explicit, type(exc).__name__)
            continue
        for row in rows:
            key, num = row[:2]
            if ((num in found and found[num] != row) or
                    (key in keys and keys[key] != num)):
                raise ValueError('conflicting registry indexes')
            found[num], keys[key] = row, num
    if not found:
        raise RuntimeError('Both registry indexes unavailable')
    return sorted(found.values(), key=lambda r: int(r[1]), reverse=True)


def scan(now, days):
    cutoff = (now.date() - dt.timedelta(days=days)).isoformat()
    seen = set()
    for page in range(1, 13):
        rows = registry_front() if page == 1 else registry_page(page, seen)
        for row in rows:
            if row[0] not in seen and row[7] >= cutoff and row[8] == '전국':
                yield row
            seen.add(row[0])
        if all(r[7] < cutoff for r in rows):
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


class ScannedTable(str):
    """A scanned table can corroborate another source, never supply unverified fields."""


def registered_table(page, url, row, info, now):
    try:
        return result_pdf(page, url)
    except ValueError as exc:
        if str(exc) != 'result links: 0':
            raise
        html = support.rendered(url)
        if not html:
            raise
        dynamic = Page(html)
        if metadata(row, dynamic) != info or not clear_for_release(info, dynamic, now):
            raise ValueError('rendered registration changed')
        return result_pdf(dynamic, url)


def result_pdf(page, referer):
    # Only the visible results attachment, never the questionnaire or rollup appendix.
    links = []
    for i, call in page.links:
        before = re.sub(r'\s+', '', ''.join(page.parts[:i]))
        if '결과분석자료' not in before or '붙임자료' in before or not call.startswith('javascript:view('):
            continue
        args = re.findall(r"'([%A-Za-z0-9_+=/.-]+)'", call)
        if len(args) == 4 and args[2] == 'B0000005':
            name = page.parts[i] if i < len(page.parts) else ''
            url = ('https://www.nesdc.go.kr/portal/cmm/fms/FileDown.do?' +
                   '&'.join(k+'='+v for k, v in zip(('atchFileId','fileSn','bbsId','bbsKey'), args)))
            links.append((name, url))
    if len(links) > 1:
        weekly = [(name, url) for name, url in links if not re.search(r'월간|연간|통합', name)]
        if len(weekly) == 1:
            links = weekly
    if len(links) != 1:
        raise ValueError(f'result links: {len(links)}')
    target = links[0][1]
    try:
        data = get(target, referer)
    except HTTPError as exc:
        if exc.code < 500:
            raise
        data = b''
    except OSError:
        data = b''
    if not data.startswith(b'%PDF-'):
        data = support.rendered(referer, target)
    if not data or not data.startswith(b'%PDF-'):
        raise ValueError('non-PDF attachment')
    table = subprocess.run(['pdftotext','-layout','-f','1','-l','90','-','-'],input=data,
                           capture_output=True, timeout=25, check=True).stdout.decode()
    if not table.strip() or (len(data) > 5000 and len(re.findall('[가-힣]',table)) < 20):
        return ScannedTable(support.ocr_pdf(data))
    return table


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
    aliases = {'한국갤럽조사연구소':'한국갤럽',
               '한국사회여론연구소':'한국사회여론연구소(ksoi)',
               '케이에스오아이(한국사회여론연구소)':'한국사회여론연구소(ksoi)'}
    org = aliases.get(org, org)
    nbs_orgs = ('한국리서치', '케이스탯리서치', '코리아리서치', '엠브레인퍼블릭')
    def own(s):
        base = re.sub(r'[·ㆍ∙/]+', '/', s).removesuffix('자체조사')
        return aliases.get(base, base).removesuffix('(ksoi)')
    text = page.text.casefold()
    # NBS is a four-agency joint CATI survey whose lead registrant rotates across the four firms.
    if (any(name in org for name in nbs_orgs)
            and all(name in client for name in nbs_orgs)
            and mode == '무선전화면접'
            and '조사방법1무선전화면접100%' in text
            and '가상번호' in frame):
        return next((old for old in polls['records'] if old.get('id') == 'nbs'), None)
    mixed_match = re.search(r'조사방법1(무선ars|무선전화면접)([\d.]+)%.*?조사방법2(유선ars|유선전화면접)([\d.]+)%', text)
    for old in polls['records']:
        if aliases.get(normalized(old['agency']), normalized(old['agency'])) != org or own(normalized(old['client'])) != own(client):
            continue
        method = normalized(old['method'])
        if '100%' in method:
            if mode not in ('무선ars','무선전화면접') or '조사방법1'+mode+'100%' not in text:
                continue
            if (('ars' in mode) == ('ars' in method)
                    and ('rdd' in frame) == ('rdd' in method)
                    and ('가상번호' in frame) == ('가상번호' in method)):
                return old
        elif mixed_match:
            m1, p1, m2, p2 = mixed_match.groups()
            if abs(float(p1) + float(p2) - 100.0) > 0.25:
                continue
            want_m1 = '무선ars' if '무선ars' in method else '무선전화면접' if '무선전화면접' in method else ''
            want_m2 = '유선ars' if '유선ars' in method else '유선전화면접' if '유선전화면접' in method else ''
            if (m1 == want_m1 and m2 == want_m2
                    and ('rdd' in frame) == ('rdd' in method)
                    and ('가상번호' in frame) == ('가상번호' in method)):
                return old
    return None


def public_registration(info, page, now):
    text = page.text.split('등록글번호')[-1].split('목록')[0]
    if (info['scheduled'] > now or
            re.search(r'공표.{0,4}(?:금지|불가|제한)|위법결정|등록취소|공표중지', text)):
        return False
    if '정당자체' in text or not re.search(r'조사대상전국.{0,15}18세이상',text):
        return False
    return True


def clear_for_release(info, page, now):
    return public_registration(info, page, now) and has_result(page)


def restricted(now):
    # The two public lists are sorted by most recent decision. A recent decision
    # suspends auto-publication for review, even if the item is not a national poll.
    for name in ('list', 'partList'):
        page = Page(support.readable(get, 'https://www.nesdc.go.kr/portal/content/qpis/'+name+'.do',
                                     lambda body: bool(re.search(r'Total[0-9,]+건', Page(body).text))))
        count = int(field(r'Total([0-9,]+)건', page.text).replace(',',''))
        if count:
            dates = re.findall(DATE, page.text.split('등록번호')[-1])
            if not dates or max(dates) >= (now.date()-dt.timedelta(days=28)).isoformat():
                return True
    return False


def agency_title_match(old, title):
    title = normalized(title)
    oid = old.get('id')
    return (normalized(old['agency'].split('(')[0]) in title
            or (oid == 'ksoi-ars' and 'ksoi' in title)
            or (oid == 'gallup' and '갤럽' in title)
            or (oid == 'nbs' and any(k in title for k in ('nbs', '엠브레인퍼블릭', '케이스탯리서치'))))


def client_title_match(old, title):
    if '자체' in old['client']:
        return False
    title = normalized(title)
    return any(normalized(part) in title for part in re.split(r'[·ㆍ∙/]+', old['client']) if part.strip())


def news_items(file, field):
    # Optional discovery inputs must not prevent reading the direct sources.
    try:
        items = json.loads(Path(file).read_text()).get(field)
        if not isinstance(items, list):
            raise ValueError('invalid index')
    except (OSError, ValueError, AttributeError) as exc:
        print('Optional index unavailable:', file, type(exc).__name__)
        return []
    return [a for a in items if isinstance(a, dict)
            and all(isinstance(a.get(k), str) for k in ('url', 'title'))
            and isinstance(a.get('seendate', ''), str)
            and re.match(r'^https://[a-zA-Z0-9.-]+/', a['url'])]


def coverage(old, info, levels):
    """Require independently published coverage of this exact national sample."""
    candidates = news_items('news.json', 'pollCandidates')
    day = info['scheduled'].date()
    def rank(item):
        return agency_title_match(old, item['title']) or client_title_match(old, item['title'])
    # Attachments often appear 24–48 hours later, after headlines roll off the live feed.
    archive = Path('archive.json')
    if archive.exists():
        candidates += [item for item in news_items('archive.json', 'articles')
                       if rank(item) or re.search('지지율|직무평가|국정수행',item['title'])]
    attempted = set()
    for item in sorted(candidates, key=rank, reverse=True):
        link = item['url']
        if urlsplit(link).netloc not in MEDIA or not link.startswith('https://'):
            continue
        try:
            seen = dt.datetime.strptime(item.get('seendate',''), '%Y%m%dT%H%M%SZ').replace(
                tzinfo=dt.timezone.utc).astimezone(KST)
        except ValueError:
            continue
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


MEDIA = {'www.businesspost.co.kr','m.businesspost.co.kr','www.wikitree.co.kr',
         'www.yna.co.kr','www.newsis.com','www.news1.kr','www.kmib.co.kr',
         'www.donga.com','www.hani.co.kr','www.hankookilbo.com','www.fnnews.com',
         'www.edaily.co.kr','www.chosun.com','biz.chosun.com','www.khan.co.kr',
         'www.ytn.co.kr','www.pressian.com','www.seoul.co.kr','www.sedaily.com',
         'www.ohmynews.com','www.munhwa.com','www.segye.com','www.hankyung.com',
         'imnews.imbc.com','news.kbs.co.kr','biz.heraldcorp.com',
         'www.newdaily.co.kr', 'kpinews.kr', 'www.kpinews.kr',
         'www.polinews.co.kr', 'polinews.co.kr', 'www5.ajunews.com', 'weekly.khan.co.kr',
         'www.newstomato.com', 'm.newstomato.com', 'www.everynews.co.kr',
         'www.pennmike.com', 'www.straightnews.co.kr', 'www.newscj.com', 'cdn.newscj.com',
         'www.kukinews.com', 'm.kukinews.com', 'www.mindlenews.com',
         'view.asiae.co.kr', 'www.asiae.co.kr', 'www.newspim.com',
         'www.mt.co.kr', 'www.mk.co.kr', 'www.nocutnews.co.kr',
         'www.joongang.co.kr', 'news.jtbc.co.kr', 'news.sbs.co.kr', 'rss.donga.com'}


def date_span_pattern(start_iso, end_iso):
    s = dt.date.fromisoformat(start_iso)
    e = dt.date.fromisoformat(end_iso)
    if s == e:
        return rf'(?<!\d)(?:{s.month}월)?0?{s.day}일'
    if s.month == e.month:
        return (rf'(?:(?<!\d){s.day}(?:일)?(?:부터|과|,|[~∼·ㆍ-])(?:같은달)?{e.day}일'
                rf'|(?<!\d){s.month}\.0?{s.day}[~∼-](?:{e.month}\.)?0?{e.day}(?!\d))')
    return (rf'(?:(?<!\d)(?:{s.month}월)?0?{s.day}일?(?:부터|과|,|[~∼·ㆍ-])(?:{e.month}월|다음달|익월)0?{e.day}일'
            rf'|(?<!\d){s.month}\.0?{s.day}[~∼-]{e.month}\.0?{e.day}(?!\d))')


# National results can appear before the public cross-tabs. Only accept an
# explicitly dated report for the registered sample, with all three responses.
def released_on(article, info, now):
    scheduled = info['scheduled']
    for stamp in article.published:
        try:
            when = dt.datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if not when.tzinfo:
            when = when.replace(tzinfo=KST)
        if scheduled <= when <= now and when.astimezone(KST).date() == scheduled.date():
            return True
    return False


def report_levels(article, old, info, now):
    if not released_on(article, info, now):
        return None
    s = re.sub(r'(?<=\d),(?=\d{3}명)', '', article.text)
    s = re.sub(r'(?<!\d)([1-9])천(\d{1,3})?명', lambda m: f'{int(m[1])*1000+int(m[2] or 0)}명', s)
    s = re.sub(r"""['"‘’“”]""", '', s)
    if not agency_title_match(old, s[:2500]) or ('자체' not in old['client'] and
            not client_title_match(old, s[:2500])):
        return None
    span = date_span_pattern(info['start'], info['end'])
    sample = rf'(?:전국.{{0,24}}?|(?:만18세이상)?유권자)(?<!\d){info["sample"]}명'
    interview = r'전화면접|CATI|전화조사원|전화인터뷰'
    auto = r'자동응답|ARS'
    mode, other = (auto, interview) if 'ARS' in old['method'] else (interview, auto)
    if not re.search(mode, s, re.I):
        return None
    # When CATI and ARS share one story, bind both the sample and the
    # approval paragraph to the same named method.
    mixed = re.search(other, s, re.I)
    if mixed and old.get('id') not in ('flower-cati', 'flower-ars'):
        return None
    if mixed:
        blocks = re.split(r'(?=전화면접조사|ARS조사|자동응답조사)', s, flags=re.I)
        blocks = [b for b in blocks if re.match(mode, b, re.I) and not re.search(other, b, re.I)]
        if not any(re.search(span + '.{0,15}' + sample, b[:150]) or
                   ('같은기간' in b[:45] and re.search(sample, b[:100]) and
                    re.search(span + r'.{0,15}전국.{0,25}\d+명.{0,90}' +
                              r'(?:ARS|자동응답|전화면접)조사.{0,20}같은기간' + sample, s, re.I))
                   for b in blocks):
            return None
    else:
        if not re.search(span + '.{0,35}' + sample, s):
            return None
        blocks = [s]
    if len(set(re.findall(r'전국.{0,24}?(?<!\d)(\d{3,5})명', s))) > (2 if mixed else 1):
        return None
    number = r'(\d{1,2}(?:\.\d+)?|100)%(?![pP포])'
    delta = r'(?:(?:직전조사|지난주|2주전)[^%]{0,18}?\d+(?:\.\d+)?%(?:포인트|p|P)?(?:하락한|상승한|오른|내린|떨어진|줄어든|늘어난))'
    pos_pre = r'(?:(?:매우잘함|아주잘함)\d+(?:\.\d+)?%[,·]?(?:잘하는편|다소잘함)\d+(?:\.\d+)?%를?합한|' + delta + r')?'
    neg_pre = r'(?:\d+(?:\.\d+)?%에서|(?:잘못하는편|다소잘못함)\d+(?:\.\d+)?%[,·]?(?:매우잘못함|아주잘못함)\d+(?:\.\d+)?%를?합한|' + delta + r')?'
    results = set()
    for block in blocks:
        for hit in re.finditer(r'대통령(?:의|이)?(?:국정(?:운영|수행)?|직무|지지율)', block):
            part = block[hit.start():hit.end()+360]
            before = block[max(0,hit.start()-35):hit.start()]
            if re.search(r'지역별|연령별|연령대별|세대별|지지층|중도층|지난주|직전조사|지난조사|기존조사', before.split('.')[-1]):
                continue
            if re.search(r'정당지지|지역별|연령별|연령대별|세대별|지지층', part[:45]):
                continue
            match = re.match(
                r'대통령[^%]{0,30}?(?:긍정(?:평가|률)?|지지율|잘하고있다는(?:응답|평가)?)(?:는|은|가|이|:)?' +
                pos_pre + number +
                r'.{0,120}?(?:부정(?:평가|률)?|잘못하고있다는(?:응답|평가)?|잘하지못하고있다는(?:응답|평가)?)(?:는|은|가|이|:)?' +
                neg_pre + number +
                r'.{0,110}?(?:잘모르겠다|잘모름|모름(?:[·/](?:무응답|유보))?|의견유보|무응답)(?:비율)?(?:는|은|가|이|:)?' +
                number, part)
            if not match or re.search(r'정당지지|지역별|연령별|연령대별|성별로는|세대별|지지층|직전조사\(|긍정[^%]{0,20}%에서', match[0]):
                continue
            levels = tuple(float(x) if '.' in x else int(x) for x in match.groups())
            if valid_levels(levels):
                results.add(levels)
    return next(iter(results)) if len(results) == 1 else None


POLL_FEEDS = (
    'https://www.businesspost.co.kr/rss/Article.xml',
    'https://cdn.newscj.com/rss/gns_S1N9.xml',
    'https://www.khan.co.kr/rss/rssdata/politic_news.xml',
    'https://www.kmib.co.kr/rss/data/kmibPolRss.xml',
    'https://www.yna.co.kr/rss/politics.xml',
    'https://www.hani.co.kr/rss/politics/',
    'https://rss.donga.com/politics.xml',
    'https://www.straightnews.co.kr/rss/allArticle.xml',
    'https://www.everynews.co.kr/rss/allArticle.xml',
    'https://www.polinews.co.kr/rss/allArticle.xml',
    'https://www.pennmike.com/rss/allArticle.xml',
)
POLL_TITLE = re.compile(
    r'여론조사|국정수행|국정운영|긍정평가|지지율|지지도|한국갤럽|NBS|전국지표|KSOI|리얼미터|여론조사꽃|코리아정보|조원씨앤아이|한길리서치|미디어토마토|에브리리서치|리서치웰|제로투원',
    re.I,
)
_EXTRA_TITLES = {}


@lru_cache(maxsize=1)
def extra_links():
    """Supplement the regular news feed, which can miss niche polling reports."""
    links = []
    _EXTRA_TITLES.clear()
    for feed_url in POLL_FEEDS:
        try:
            feed = get(feed_url).decode('utf-8', 'replace')
            found = 0
            for item in re.findall(r'<item\b.*?</item>', feed, re.S):
                title_m = re.search(r'<title>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</title>', item, re.S)
                title = unescape(title_m[1].strip()) if title_m else ''
                if not POLL_TITLE.search(title):
                    continue
                link = re.search(r'<link>\s*(?:<!\[CDATA\[)?(https://[^<\]]+)', item)
                if link:
                    url = unescape(link[1].strip())
                    if 'utm_source=' in url:
                        url = url.split('?', 1)[0].rstrip('/')
                    links.append(url)
                    _EXTRA_TITLES.setdefault(url, title)
                    found += 1
                    if found >= 4:
                        break
        except (OSError, ValueError) as exc:
            print('Poll RSS unavailable:', feed_url, type(exc).__name__)
    try:
        politics = get('https://www.wikitree.co.kr/categories/4').decode('utf-8', 'replace')
        for path, title in re.findall(r'<a\b[^>]*href=["\'](?:https://www.wikitree.co.kr)?(/articles/\d+)["\'][^>]*>(.*?)</a>', politics, re.S):
            if re.search('여론조사|지지율|대통령|긍정평가|국정평가|김어준|조사결과|%', title):
                url = 'https://www.wikitree.co.kr' + path
                links.append(url)
                _EXTRA_TITLES.setdefault(url, unescape(re.sub(r'<[^>]+>', '', title)))
    except (OSError, ValueError) as exc:
        print('Politics index unavailable:', type(exc).__name__)
    links = tuple(dict.fromkeys(links))[:36]
    if not links:
        print('No supplementary poll links in public feeds')
    return links


@lru_cache(maxsize=64)
def report_page(link):
    try:
        article = Page(support.readable(get, link, lambda body:
            bool(re.search('국정|직무|대통령|지지율|지지도', Page(body).text)
                 and re.search(r'\d+(?:\.\d+)?%', Page(body).text))))
    except (OSError, ValueError):
        return None
    if not article.published:
        host = urlsplit(link).netloc
        if host == 'www.wikitree.co.kr':
            stamp = re.search(r'작성일\s*(\d{4}-\d\d-\d\d\s+\d\d:\d\d)', ' '.join(article.parts))
        elif host == 'www.pennmike.com':
            stamp = re.search(r'입력\s*(\d{4}\.\d\d\.\d\d\s+\d\d:\d\d(?::\d\d)?)',
                              ' '.join(article.parts))
        elif host in ASIAE | NEWSIS:
            stamp = re.search(r'(?:입력|등록)\s*(\d{4}\.\d\d\.\d\d\s+\d\d:\d\d(?::\d\d)?)',
                              ' '.join(article.parts))
        elif host.endswith('.businesspost.co.kr'):
            stamp = re.search(r'(\d{4}-\d\d-\d\d\s+\d\d:\d\d:\d\d)', ' '.join(article.parts[:50]))
        else:
            stamp = None
        if stamp:
            article.published.append(stamp[1].replace('.', '-'))
    return article


def flower_links():
    """The mobile politics section remains available when the XML feed fails."""
    base = 'https://m.businesspost.co.kr/BP?command=sub&sub=6'
    try:
        body = support.readable(get, base, lambda html: '여론조사꽃' in re.sub(r'\s+', '', html))
    except (OSError, ValueError) as exc:
        print('BusinessPost section unavailable:', type(exc).__name__)
        return []
    found = []
    for href, label in re.findall(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', body, re.S | re.I):
        url = urlsplit(urljoin(base, unescape(href)))
        if url.netloc not in ('www.businesspost.co.kr', 'm.businesspost.co.kr') or url.path != '/BP':
            continue
        num = re.search(r'(?:^|&)num=(\d+)(?:&|$)', url.query)
        title = re.sub(r'<[^>]*>|\s+', '', unescape(label))[:120]
        if num and '여론조사꽃' in title and re.search('긍정|지지율|대통령|국정', title):
            found.append('https://m.businesspost.co.kr/BP?command=article_view&num=' + num[1])
    print('BusinessPost Flower reports:', len(set(found)))
    return list(dict.fromkeys(found))[:4]


@lru_cache(maxsize=24)
def desk_links(series, agency):
    """Independent paths for each pollster/client when RSS misses a release."""
    found = []
    for host in support.DESKS.get(series, ()):
        if host == 'm.businesspost.co.kr':
            continue  # Handled by the dedicated politics-section reader.
        if host not in MEDIA | HOSTS:
            continue
        base = 'https://' + host + '/'
        try:
            html = support.readable(get, base, lambda s: bool(re.search(r'<a\b[^>]*href=', s, re.I)))
            for href, body in re.findall(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
                title = re.sub(r'<[^>]*>|\s+', '', unescape(body))[:170]
                fair_approval = (series == 'fair' and '펜앤여론조사' in title
                                 and re.search(r'(?:李|이재명|대통령)긍정(?:평가)?\d', title))
                if not fair_approval and not re.search(r'대통령|지지율|지지도|긍정평가|국정|주간집계|여론조사꽃|ARS조사', title):
                    continue
                url = urljoin(base, unescape(href)).replace('http://', 'https://', 1).split('#')[0]
                parts = urlsplit(url)
                if (parts.netloc != host or parts.scheme != 'https' or len(url)>600
                        or (parts.path in ('','/') and not parts.query)):
                    continue
                if series == 'realmeter-asiae-weekly-ars' and not re.search(r'리얼미터|주간집계|주간동향', title):
                    continue
                if series.startswith('flower-') and not re.search('여론조사꽃|ARS|전화면접',title):
                    continue
                found.append((bool(fair_approval) or agency in title, url))
        except (ValueError, OSError):
            print('Publication index unavailable:',host)
    return list(dict.fromkeys(u for _,u in sorted(found, key=lambda pair: not pair[0])))[:6]


def early_result(old, info, now):
    if now - info['scheduled'] > dt.timedelta(hours=48):
        return None
    day = info['scheduled'].date()
    candidates = news_items('news.json', 'pollCandidates') + news_items('archive.json','articles')
    links = [a['url'] for a in candidates if a.get('seendate','')[:8] in {
        day.strftime('%Y%m%d'), (day-dt.timedelta(days=1)).strftime('%Y%m%d')}
        and (agency_title_match(old, a['title']) or client_title_match(old, a['title']))]
    if old['id'] in ('flower-cati', 'flower-ars'):
        links = flower_links() + links
    sup = list(extra_links())
    sup.sort(key=lambda u: agency_title_match(old, _EXTRA_TITLES.get(u, '')) or client_title_match(old, _EXTRA_TITLES.get(u, '')), reverse=True)
    matches = {}
    tried = set()
    def inspect(candidates):
        for link in candidates:
            if link in tried or not link.startswith('https://') or urlsplit(link).netloc not in MEDIA:
                continue
            tried.add(link)
            article = report_page(link)
            if article:
                levels = report_levels(article, old, info, now)
                if levels:
                    matches.setdefault(levels, link)
    # A publisher's survey can be buried under its issue stories in RSS.
    # Check the approval headline as well, even when a syndication matched.
    if old['id'] == 'fair':
        inspect(desk_links(old['id'], old['agency']))
    inspect(list(dict.fromkeys(links))[:6] + sup)
    if not matches and old['id'] != 'fair':
        inspect(desk_links(old['id'], old['agency']))
    if len(matches) > 1:
        raise ValueError('conflicting published totals')
    return next(iter(matches.items()), None)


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
    dates = date_span_pattern(info['start'], info['end'])
    sample = r'(?:전국.{0,28}?|(?:만18세이상)?유권자)(?<!\d)' + str(info['sample']) + r'명'
    def pct(number):
        return r'(?<![.\d])'+re.escape(f'{number:g}')+r'(?:\.0)?%(?![pP포])'
    body = re.sub(r'(?<!\d)([1-9])천(\d{1,3})?명', lambda m: f'{int(m[1])*1000+int(m[2] or 0)}명', article.text.replace(',', ''))
    for hit in re.finditer('대통령.{0,18}(?:직무|국정|지지율)', body):
        s = body[max(0,hit.start()-400):hit.end()+700]
        if not agency_title_match(old, s):
            continue
        if '자체' not in old['client'] and not client_title_match(old, s):
            continue
        mode = r'자동응답|ARS' if 'ARS' in old['method'] else '전화면접|전화조사원|전화인터뷰'
        if (re.search(mode,s,re.I) and re.search(dates,s) and re.search(sample,s)
                and re.search(r'(?:긍정|잘하고있|지지율).{0,60}?'+pct(levels[0]),s)
                and re.search(r'(?:부정|잘못하고있|잘하지못).{0,60}?'+pct(levels[1]),s)):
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
    return [float(v) if '.' in v else int(v) for v in re.findall(r'\d+(?:\.\d+)?|\.\d+', line)]


HANGIL_SERIES = {'hangil', 'hangil-kna25-polynews-mixed-ars', 'hangil-kna25-mixed-ars'}


def unpack(series, nums, count):
    if not nums or nums[0] != count:
        return None
    if series in ('kir-newscj-ars','every') and len(nums)==9:
        n,w,y,b,a,c,d,e,u = nums
    elif series in HANGIL_SERIES and len(nums)==9:
        n,w,a,c,y,b,d,e,u = nums
    elif series == 'nbs' and len(nums)==10:
        n,w,a,c,d,e,u,y,b,total = nums
        if total != 100 or not all(type(v) is int for v in (a,c,d,e,u,y,b)):
            return None
        if (not all(0 <= v <= 100 for v in (a,c,d,e))
                or not valid_levels((y,b,u))
                or abs(a+c-y) > 1 or abs(d+e-b) > 1):
            return None
        return (y,b,u),(a,c,d,e,u)
    elif series == 'zerotoone-kpinews-ars' and len(nums)==7:
        # Only the five individual responses are printed in the KPI table.
        n,w,a,c,d,e,u = nums
        y,b = round(a+c, 1), round(d+e, 1)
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
    elif series == 'ksoi-ars' and len(nums)==11:
        n,w,a,c,d,e,u,y,b,u2,total = nums
        if u != u2 or total != 100:
            return None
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


AGE_ALIASES = {
    '1829세': ('1829세', '1820대', '1829'),
    '30대': ('30대', '3039세', '3039'),
    '40대': ('40대', '4049세', '4049'),
    '50대': ('50대', '5059세', '5059'),
    '60대': ('60대', '6069세', '6069'),
    '70세이상': ('70세이상', '70대이상', '70'),
}


def extract_groups(lines, series, groups):
    out = {}
    for kind, entries in groups.items():
        rows = []
        for label, count in entries:
            pattern = re.sub(r'[^가-힣0-9]', '', label)
            aliases = AGE_ALIASES.get(pattern, (pattern,)) if kind == 'ages' else (pattern,)
            matches = set()
            for line in lines:
                pieces = re.split(r'\s+(?=\(?\d[\d,]*\)?\s)',line.strip(),maxsplit=1)
                if len(pieces)!=2:
                    continue
                head = re.sub(r'[^가-힣0-9]', '', pieces[0])
                if not any((head.endswith(a) and (len(head) == len(a) or not head[-len(a)-1].isdigit()))
                           if a.isdigit() else head.endswith(a) for a in aliases):
                    continue
                got = unpack(series,parse_numbers(pieces[1]),count)
                if got:
                    matches.add(got[0][:2])
            rows.append([label,count, *next(iter(matches))] if len(matches)==1 else [label,count])
        out[kind] = rows
    return out


def read_numbered_table(series, table, sample, groups):
    """Bind the numbered presidential question to its own cross-tab(s)."""
    kpi = series == 'zerotoone-kpinews-ars'
    title = '국정운영평가' if kpi else '국정운영지지도'
    question = r'Q(\d+)\.' if kpi else r'문(\d+)\)'
    topic = r'대통령의?국정운영' if kpi else r'대통령의?직무수행'
    pages = [[line.strip() for line in sheet.splitlines() if line.strip()]
             for sheet in table.split('\f')]
    numbers = set()
    for page in pages:
        heading = re.sub(r'\s+', '', ''.join(page[:3]))
        found = re.search(title + question + '.{0,35}?' + topic, heading)
        if found:
            numbers.add(found[1])
    if len(numbers) != 1:
        raise ValueError('missing or ambiguous presidential question')
    number = numbers.pop()
    label = (rf'■?표{number}\.{title}' if kpi else rf'【표{number}-([12])】{title}')
    row = r'\[전\s*체\]' if kpi else r'전\s*체'
    sections = {}
    for page in pages:
        if not page:
            continue
        found = re.fullmatch(label, re.sub(r'\s+', '', page[0]))
        if not found:
            continue
        section = '1' if kpi else found[1]
        totals = [(i, m[1]) for i, line in enumerate(page)
                  if (m := re.fullmatch(row + r'\s+(.+)', line))]
        if section in sections or len(totals) != 1:
            raise ValueError('duplicate or missing national row')
        i, text = totals[0]
        header = re.sub(r'\s+', '', ''.join(page[1:i]))
        markers = (('조사완료가중값적용', '매우잘하고잘하는잘못하는', '잘못하고잘모르겠다')
                   if kpi else ('조사가중값','긍정부정','잘하고편이다모르겠','(1)+(2)(3)+(4)'))
        if not all(m in header for m in markers):
            raise ValueError('unexpected response columns')
        if not re.fullmatch(r'\([\d,]+\)\s+\([\d,]+\)' +
                            r'(?:\s+\d{1,3}(?:\.\d)?){%d}' % (5 if kpi else 7), text):
            raise ValueError('unexpected national row')
        nums = parse_numbers(text)
        result = unpack(series, nums, sample)
        if not result or nums[1] != sample:
            raise ValueError('invalid percentages or sample')
        sections[section] = result, page[i+1:]
    if set(sections) != ({'1'} if kpi else {'1','2'}):
        raise ValueError('missing national cross-tab')
    (levels, detail), rows = sections['1']
    if not kpi and sections['2'][0] != (levels, detail):
        raise ValueError('conflicting national cross-tabs')
    return levels, detail, extract_groups(rows, series, groups)


def read_ksoi_table(table, sample, groups):
    sections = []
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        heading = next((i for i,line in enumerate(lines[:5])
                        if re.fullmatch(r'【표\d+】이재명대통령국정운영평가',
                                        re.sub(r'\s+', '', line))), None)
        if heading is None:
            continue
        totals = [(i, line) for i,line in enumerate(lines)
                  if re.match(r'^전\s*체\s+\([\d,]+\)',line)]
        if len(totals) != 1:
            raise ValueError('KSOI national row missing or duplicate')
        i, line = totals[0]
        header = re.sub(r'\s+', '', ''.join(lines[heading+1:i]))
        if not all(marker in header for marker in ('사례수','조사','가중값','긍정','부정','잘모름','계')):
            raise ValueError('KSOI table header changed')
        nums = parse_numbers(line)
        parsed = unpack('ksoi-ars', nums, sample)
        if not parsed or nums[1] != sample:
            raise ValueError('KSOI national sample/percentages invalid')
        sections.append((parsed, lines[i+1:]))
    if len(sections) != 2 or sections[0][0] != sections[1][0]:
        raise ValueError('KSOI cross-tabs missing or disagree')
    (levels, detail), rows = sections[0]
    return levels, detail, extract_groups(rows,'ksoi-ars',groups)


def ksoi_question_rows(table, sample, source):
    # Known nationwide tables, exact heading, repeated total rows and column markers.
    specs = {
        '경제전망': ('향후 우리나라 경제 전망', ('좋아질것','나빠질것','긍정','부정','잘모름'), ['좋아질 것','나빠질 것','잘 모름'], 11, [7,8,9]),
        '한반도평화전망': ('향후 한반도 평화 전망', ('좋아질것','나빠질것','긍정','부정','잘모름'), ['좋아질 것','나빠질 것','잘 모름'], 11, [7,8,9]),
        '정당지지도': ('정당 지지도', ('더불어','국민의힘','조국','진보당','개혁신당','그외','없음','잘모름'), ['더불어민주당','국민의힘','조국혁신당','진보당','개혁신당','기타 정당','지지 정당 없음','잘 모름'], 11, list(range(2,10))),
        '국정운영긍정평가분야': ('대통령이 직무를 가장 잘 수행하고 있다고 보는 분야', ('국민통합','경제회복','외교안보','복지노동','없음','잘모름'), ['국민통합','내란세력 척결','경제회복','외교안보','복지노동','기타','없음','잘 모름'], 11, list(range(2,10))),
        '국정운영부정평가분야': ('대통령이 직무를 가장 잘못 수행하고 있다고 보는 분야', ('국민통합','경제회복','외교안보','복지노동','없음','잘모름'), ['국민통합','내란세력 척결','경제회복','외교안보','복지노동','기타','없음','잘 모름'], 11, list(range(2,10))),
        '조희대대법원장탄핵심판결과전망': ('조희대 대법원장 탄핵심판 결과 전망', ('인용해','기각할것','각하할것','잘모름'), ['인용·파면','기각','각하','잘 모름'], 7, list(range(2,6))),
        '국민배당에대한찬반': ('국민배당에 대한 찬반', ('찬성한다','반대한다','잘모름'), ['찬성','반대','잘 모름'], 6, list(range(2,5))),
        '한국은행본점의지방이전에대한찬반': ('한국은행 본점의 지방 이전에 대한 찬반', ('찬성한다','반대한다','잘모름'), ['찬성','반대','잘 모름'], 6, list(range(2,5))),
    }
    found = {}
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        for i,line in enumerate(lines[:5]):
            heading = re.fullmatch(r'【표\d+】(.+)', re.sub(r'\s+', '', line))
            if not heading or heading[1] not in specs:
                continue
            key = heading[1]
            title, markers, labels, size, positions = specs[key]
            totals = [(j,v) for j,v in enumerate(lines) if re.match(r'^전\s*체\s+\([\d,]+\)',v)]
            if len(totals) != 1:
                continue
            j,v = totals[0]
            header = re.sub(r'\s+', '', ''.join(lines[i+1:j]))
            nums = parse_numbers(v)
            if (not all(m in header for m in markers) or len(nums) != size
                    or nums[:2] != [sample,sample] or nums[-1] != 100):
                continue
            values = tuple(nums[pos] for pos in positions)
            if min(values)<0 or max(values)>100 or abs(sum(values)-100)>.31:
                continue
            found.setdefault(key, []).append(values)
    return [[specs[k][0], source, [list(x) for x in zip(specs[k][2],v[0])]]
            for k,v in found.items() if len(v)==2 and v[0]==v[1]]


def try_ksoi_primary(info, now, groups):
    try:
        return ksoi_primary(info, now, groups)
    except (OSError, ValueError, subprocess.SubprocessError, IndexError) as exc:
        print('KSOI primary pending:', type(exc).__name__, str(exc)[:100])
        return None


def ksoi_primary(info, now, groups):
    # A pollster's public, dated PDF need not wait for the registry's delayed copy.
    base = 'https://ksoi.org/83'
    listing = support.readable(get, base, lambda body: '정기여론조사결과보고서' in body)
    start, end = (dt.date.fromisoformat(info[k]) for k in ('start','end'))
    end_year = r'(?:' + re.escape(end.strftime('%y.')) + r')' + ('' if start.year != end.year else '?')
    span = (re.escape(start.strftime('%y.%m.%d')) + r'\s*[. ]?[-~–]\s*'
            + end_year + re.escape(end.strftime('%m.%d')))
    links = set()
    for href, body in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', listing, re.S):
        label = unescape(re.sub(r'<[^>]+>', '', body))
        if '정기여론조사결과보고서' in label and re.search(span, label):
            link = urljoin(base, unescape(href))
            parts = urlsplit(link)
            if parts.netloc in ('ksoi.org','www.ksoi.org') and parts.path.rstrip('/')=='/83' and 'bmode=view' in parts.query and re.search(r'(?:^|&)idx=\d+(?:&|$)',parts.query):
                links.add(link)
    if len(links)!=1:
        return None
    source = links.pop()
    html = support.readable(get, source, lambda body: 'data-msa-file-url' in body)
    if not released_on(Page(html), info, now):
        return None
    # Exact report attachment, not the shorter press release or questionnaire.
    paths = set(re.findall(r'data-msa-file-url="(S202011108c86bad3f4936/[A-Za-z0-9]+\.pdf)"[^>]*>\s*<p class="tit">[^<]*결과보고서[^<]*정기여론조사\.pdf</p>',html))
    if len(paths)!=1:
        return None
    pdf = get('https://cdn.imweb.me/upload/'+paths.pop())
    if not pdf.startswith(b'%PDF-'):
        raise ValueError('KSOI attachment is not PDF')
    table = subprocess.run(['pdftotext','-layout','-f','1','-l','90','-','-'], input=pdf,
                           capture_output=True, timeout=25, check=True).stdout.decode()
    levels, detail, dem = ksoi_primary_table(table,info,groups)
    questions = [['대통령 국정수행 평가 세부 응답',source,[list(x) for x in zip(
        ['매우 잘함','잘하는 편','잘못하는 편','매우 잘못함','모름·무응답'],detail)]]]
    questions.extend(ksoi_question_rows(table,info['sample'],source))
    return levels, source, dem, questions


def ksoi_primary_table(table, info, groups):
    intro = re.sub(r'\s+', '', table.split('\f')[2]).replace(',','')
    intro = re.sub(r'(?<=\d)\.0(?=%)', '', intro)
    start,end = (dt.date.fromisoformat(info[k]) for k in ('start','end'))
    date = f'조사기간{start.year}년{start.month}월{start.day}일~{end.month}월{end.day}일'
    markers = (date, f'조사대상전국만18세이상{info["sample"]}명',
               f'응답률{info["rate"]:g}%', f'표본오차95%신뢰수준에서±{info["margin"]:g}%P',
               '무선ARS자동응답조사(무선100%)','통신사제공무선가상번호',
               '조사기관한국사회여론연구소(KSOI)')
    if not all(m in intro for m in markers):
        raise ValueError('KSOI PDF registration metadata mismatch')
    return read_ksoi_table(table,info['sample'],groups)


def try_gallup_primary(info, now, groups):
    try:
        return gallup_primary(info, now, groups)
    except (OSError, ValueError, subprocess.SubprocessError, IndexError) as exc:
        print('Gallup primary pending:', type(exc).__name__, str(exc)[:100])
        return None


def gallup_primary_parse(html, info):
    s = re.sub(r'(?<=\d),(?=\d{3}명)', '', Page(html).text)
    s = re.sub(r'(?<=\d)\.0(?=%)', '', s)
    start, end = (dt.date.fromisoformat(info[k]) for k in ('start', 'end'))
    if start.year == end.year and start.month == end.month:
        span = rf'조사기간:{start.year}년{start.month}월{start.day}일?[~∼-]{end.day}일'
    elif start.year == end.year:
        span = rf'조사기간:{start.year}년{start.month}월{start.day}일?[~∼-]{end.month}월{end.day}일'
    else:
        span = rf'조사기간:{start.year}년{start.month}월{start.day}일?[~∼-]{end.year}년{end.month}월{end.day}일'
    markers = (f'전국만18세이상{info["sample"]}명',
               f'응답률:{info["rate"]:g}%',
               f'표본오차:±{info["margin"]:g}%포인트',
               '전화조사원인터뷰(CATI)',
               '무선전화가상번호')
    if not re.search(span, s) or not all(m in s for m in markers):
        raise ValueError('Gallup report registration metadata mismatch')
    hit = re.search(
        r'대통령직무수행평가.{0,220}?(\d{1,2})%가긍정평가했고(\d{1,2})%는부정평가했다\.(\d{1,2})%는의견을유보했다',
        s)
    if not hit:
        raise ValueError('Gallup national approval sentence missing')
    levels = tuple(int(x) for x in hit.groups())
    if not valid_levels(levels):
        raise ValueError('Gallup national percentages invalid')
    return levels


def gallup_primary(info, now, groups):
    """Fetch Gallup Korea Daily Opinion directly from gallup.co.kr on release day."""
    if info['scheduled'] > now:
        return None
    listing = support.readable(get, 'https://www.gallup.co.kr/gallupdb/report.asp', lambda s: 'fn_viewContents' in s, 'cp949')
    day = info['scheduled'].date().isoformat()
    matches = [seq for seq, _title, pub in re.findall(
        r"fn_viewContents\('(\d+)'\)[^>]*>([^<]*데일리\s*오피니언\s*제\s*\d+\s*호[^<]*)</a></span>\s*<span[^>]*>\s*(\d{4}/\d{2}/\d{2})",
        listing) if pub.replace('/', '-') == day]
    if len(matches) != 1:
        return None
    source = 'https://www.gallup.co.kr/gallupdb/reportContent.asp?seqNo=' + matches[0]
    html = support.readable(get, source, lambda s: '대통령' in s and '조사' in s, 'cp949')
    html_levels = gallup_primary_parse(html, info)
    pdfs = sorted(set(re.findall(
        r'https://www\.gallup\.co\.kr/dir/GallupKoreaDaily/GallupKoreaDailyOpinion_\d+\(\d{8}\)\.pdf',
        html)))
    if len(pdfs) == 1:
        try:
            pdf = get(pdfs[0], source)
            if pdf.startswith(b'%PDF-'):
                table = subprocess.run(['pdftotext', '-layout', '-f', '1', '-l', '90', '-', '-'],
                                       input=pdf, capture_output=True, timeout=25, check=True).stdout.decode()
                pdf_levels, _detail, dem = read_table('gallup', table, info['sample'], groups)
                if pdf_levels == html_levels:
                    return pdf_levels, source, dem, []
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return html_levels, source, {}, []


def try_nbs_primary(info, now, row, groups):
    try:
        return nbs_primary(info, now, row, groups)
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile, KeyError, IndexError) as exc:
        print('NBS primary pending:', type(exc).__name__, str(exc)[:100])
        return None


def nbs_primary_zip_table(zip_bytes, sample, groups, source_url):
    """Extract the official NBS cross-tab PDF from the release-day zip bundle."""
    found = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for zi in zf.infolist():
            if not zi.filename.lower().endswith('.pdf') or zi.file_size > 8_000_000:
                continue
            pdf = zf.read(zi)
            if not pdf.startswith(b'%PDF-'):
                continue
            try:
                table = subprocess.run(['pdftotext', '-layout', '-f', '1', '-l', '90', '-', '-'],
                                       input=pdf, capture_output=True, timeout=25, check=True).stdout.decode()
                levels, detail, dem = read_nbs_table(table, sample, groups)
            except (ValueError, subprocess.SubprocessError):
                continue
            questions = []
            if detail:
                options = ['매우 잘함', '잘하는 편', '잘못하는 편', '매우 잘못함', '모름·무응답']
                questions.append(['대통령 국정수행 평가 세부 응답', source_url, [list(x) for x in zip(options, detail)]])
            questions.extend(nbs_party(table, sample, source_url))
            questions.extend(nbs_issues(table, sample, source_url))
            found.append((levels, dem, questions))
    if len(found) != 1:
        raise ValueError(f'NBS zip cross-tab matches: {len(found)}')
    return found[0]


def nbs_primary_parse(html, info, now):
    page = Page(html)
    if not released_on(page, info, now):
        return None
    s = re.sub(r'(?<=\d),(?=\d{3}명)', '', page.text)
    s = re.sub(r'(?<=\d)\.0(?=%)', '', s)
    s = re.sub(r"""['"‘’“”]""", '', s)
    start, end = (dt.date.fromisoformat(info[k]) for k in ('start', 'end'))
    end_year = rf'(?:{end.year}년)' if start.year != end.year else rf'(?:{end.year}년)?'
    span = rf'조사기간:{start.year}년{start.month}월{start.day}일[~∼-]{end_year}{end.month}월{end.day}일'
    markers = ('조사지역:전국',
               f'표본크기:{info["sample"]}명',
               f'응답률:{info["rate"]:g}%',
               f'표본오차:95%신뢰수준에서±{info["margin"]:g}%point',
               '휴대전화가상번호(100%)를이용한전화면접조사')
    if not re.search(span, s) or not all(m in s for m in markers):
        return None
    hit = re.search(
        r'대통령의국정운영에대해.{0,30}?잘하고있다.{0,24}?긍정적평가는(\d{1,2})%.'
        r'{0,30}?잘못하고있다.{0,24}?부정적평가는(\d{1,2})%.'
        r'{0,24}?모름/무응답(\d{1,2})%',
        s)
    if not hit:
        return None
    levels = tuple(int(x) for x in hit.groups())
    return levels if valid_levels(levels) else None


def nbs_primary_pdf_from_board(edition, info, groups, source_url):
    board = support.readable(get,'http://nbsurvey.kr/files', lambda s: 'files?vid=' in s)
    vids = list(dict.fromkeys(re.findall(
        rf'href=["\'](http://nbsurvey\.kr/files\?vid=\d+)["\'][^>]*title=["\'][^"\']*제\s*{edition}호',
        board)))
    if len(vids) != 1:
        print(f'NBS files board vid count={len(vids)} for edition {edition}')
        return None
    post_url = vids[0]
    post_html = get(post_url, 'http://nbsurvey.kr/files').decode('utf-8', 'replace')
    bname = re.search(r'mb_options\["board_name"\]\s*=\s*"([^"]+)"', post_html)
    nonce = re.search(r'mb_options\["nonce"\]\s*=\s*"([^"]+)"', post_html)
    fcall = re.search(r"sendBoardFileData\((\d+),\s*'([^']+\.zip)'\)", post_html)
    if not (bname and nonce and fcall):
        print('NBS files post missing download params:', bool(bname), bool(nonce), bool(fcall))
        return None
    payload = (
        f'action=mb_board&mode=file&board_action=file_download'
        f'&board_name={quote(bname[1])}&file_pid={fcall[1]}'
        f'&file_name={quote(fcall[2])}&{nonce[1]}'
    ).encode()
    res = json.loads(get('http://nbsurvey.kr/wp-admin/admin-ajax.php', post_url, data=payload).decode('utf-8', 'replace'))
    fpath = res.get('data', {}).get('file_path') if res.get('state') == 'success' else None
    if not fpath:
        print('NBS ajax file_path missing:', res.get('state'), res.get('message'))
        return None
    zip_bytes = get(f'http://nbsurvey.kr/?mb_ext=file&path={fpath}&type=download', post_url)
    return nbs_primary_zip_table(zip_bytes, info['sample'], groups, source_url)


def nbs_primary(info, now, row, groups):
    """Fetch official NBS report and release-day statistical table PDF from nbsurvey.kr."""
    if info['scheduled'] > now:
        return None
    home = support.readable(get,'http://nbsurvey.kr/', lambda s: '/archives/' in s)
    urls = list(dict.fromkeys(
        url for url, title in re.findall(
            r'<a\b[^>]*href=["\'](http://nbsurvey\.kr/archives/\d+)["\'][^>]*>(.*?)</a>',
            home, re.S)
        if '전국지표조사' in re.sub(r'<[^>]+>', '', title)
    ))[:3]
    if not urls:
        print('NBS primary: no archive links on home, len=', len(home))
        return None
    source_url = detail_url(row[0])
    for url in urls:
        html = support.readable(get, url, lambda s: '표본오차' in s)
        levels = nbs_primary_parse(html, info, now)
        if not levels:
            p = Page(html)
            print('NBS primary parse miss:', url, 'pub=', p.published[:2], 'rel=', released_on(p, info, now), 'len=', len(p.text))
            continue
        ed_match = re.search(r'전국지표조사\(NBS\)\s*제\s*(\d+)\s*호', html)
        if ed_match:
            try:
                bundle = nbs_primary_pdf_from_board(ed_match[1], info, groups, source_url)
                if bundle and bundle[0] == levels:
                    return levels, source_url, bundle[1], bundle[2]
                print('NBS PDF bundle mismatch or empty:', bundle[0] if bundle else None, levels)
            except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile, KeyError) as exc:
                print('NBS PDF bundle error:', type(exc).__name__, str(exc)[:120])
        else:
            print('NBS primary: edition number missing in', url)
        return levels, source_url, {}, []
    return None


def read_hangil_table(series, table, sample, groups):
    matches = []
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        compact = re.sub(r'\s+', '', '\n'.join(lines[:16]))
        if not re.search(r'문\d+\).*대통령.*(?:국정|직무)', compact):
            continue
        totals = [(i, line) for i, line in enumerate(lines)
                  if re.match(r'^전\s*체\s+[\d,]+\s+[\d,]+\s+', line)]
        if len(totals) != 1:
            continue
        i, line = totals[0]
        header = re.sub(r'[\s\ufffd\u200b\ufeff]+', '', ''.join(lines[:i]))
        if not all(m in header for m in ('조사', '완료', '가중값', '잘하고', '잘못하고', '잘모름', '①+②', '③+④')):
            continue
        nums = parse_numbers(line)
        parsed = unpack(series, nums, sample)
        if not parsed or nums[1] != sample:
            raise ValueError('Hangil national sample/percentages invalid')
        matches.append((parsed, lines[i+1:]))
    if len(matches) != 1:
        raise ValueError('Hangil presidential table missing or ambiguous')
    (levels, detail), rows = matches[0]
    return levels, detail, extract_groups(rows, series, groups)


def hangil_party(table, sample, url):
    labels = ['더불어민주당','국민의힘','조국혁신당','진보당','개혁신당','기타 정당','지지 정당 없음','잘 모름']
    markers = ('지지하시는당','더불어','국민의힘','조국','진보당','개혁신당','기타','없다','잘모름')
    found = []
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        totals = [(i, line) for i, line in enumerate(lines)
                  if re.match(r'^전\s*체\s+[\d,]+\s+[\d,]+\s+', line)]
        if len(totals) != 1:
            continue
        i, line = totals[0]
        header = re.sub(r'[\s\ufffd\u200b\ufeff]+', '', ''.join(lines[:i]))
        if not all(m in header for m in markers):
            continue
        nums = parse_numbers(line)
        if len(nums) == 10 and nums[:2] == [sample, sample]:
            vals = nums[2:]
            if min(vals) >= 0 and max(vals) <= 100 and abs(sum(vals) - 100) <= 0.31:
                found.append(vals)
    if len(found) != 1:
        return []
    return [['정당 지지도', url, [[k, v] for k, v in zip(labels, found[0])]]]


def read_nbs_table(table, sample, groups):
    matches = []
    sample_pat = r'\((?:' + re.escape(f'{sample:,}') + '|' + str(sample) + r')\)'
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        totals = [(i, line) for i, line in enumerate(lines)
                  if '전체' in re.sub(r'\s+', '', line) and re.search(sample_pat, line)]
        if len(totals) != 1:
            continue
        i, line = totals[0]
        header = re.sub(r'[\s\ufffd\u200b\ufeff]+', '', ''.join(lines[:i]))
        if not all(m in header for m in ('국정운영평가', '대통령', '잘하고', '잘못하고', '조사', '가중값', '모름')):
            continue
        if any(bad in header for bad in ('주요정책과제', '신뢰도', '신뢰하십니까')):
            continue
        nums = parse_numbers(line)
        parsed = unpack('nbs', nums, sample)
        if not parsed or nums[1] != sample:
            raise ValueError('NBS national sample/percentages invalid')
        matches.append((parsed, lines[i+1:]))
    if len(matches) != 1:
        raise ValueError('NBS presidential table missing or ambiguous')
    (levels, detail), rows = matches[0]
    return levels, detail, extract_groups(rows, 'nbs', groups)


def nbs_party(table, sample, url):
    labels = ['더불어민주당','국민의힘','조국혁신당','개혁신당','진보당','기타 정당','지지 정당 없음','모름·무응답']
    markers = ('정당지지도','더불어','국민의힘','조국','개혁신당','진보당','정당이없','모름')
    sample_pat = r'\((?:' + re.escape(f'{sample:,}') + '|' + str(sample) + r')\)'
    found = []
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        totals = [(i, line) for i, line in enumerate(lines)
                  if '전체' in re.sub(r'\s+', '', line) and re.search(sample_pat, line)]
        if len(totals) != 1:
            continue
        i, line = totals[0]
        header = re.sub(r'[\s\ufffd\u200b\ufeff]+', '', ''.join(lines[:i]))
        if not all(m in header for m in markers):
            continue
        nums = parse_numbers(line)
        if (len(nums) == 11 and nums[:2] == [sample, sample] and nums[-1] == 100
                and all(type(v) is int for v in nums[2:10])):
            vals = nums[2:10]
            if min(vals) >= 0 and max(vals) <= 100 and abs(sum(vals) - 100) <= 2:
                found.append(vals)
    if len(found) != 1:
        return []
    return [['정당 지지도', url, [[k, v] for k, v in zip(labels, found[0])]]]


def nbs_issues(table, sample, url):
    sample_pat = r'\((?:' + re.escape(f'{sample:,}') + '|' + str(sample) + r')\)'
    out = []
    seen = set()
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        totals = [(i, line) for i, line in enumerate(lines)
                  if '전체' in re.sub(r'\s+', '', line) and re.search(sample_pat, line)]
        if len(totals) != 1:
            continue
        i, line = totals[0]
        header = re.sub(r'[\s\ufffd\u200b\ufeff]+', '', ''.join(lines[:i]))
        nums = parse_numbers(line)
        if not nums or nums[:2] != [sample, sample] or nums[-1] != 100:
            continue
        if ('국정방향성평가' not in seen and '국정방향성평가' in header
                and '올바른' in header and '잘못된' in header and len(nums) == 10
                and all(type(v) is int for v in nums[2:9])):
            vals = [nums[7], nums[8], nums[6]]
            if abs(sum(vals) - 100) <= 2:
                seen.add('국정방향성평가')
                out.append(['국정 방향성 평가', url, [['올바른 방향', vals[0]], ['잘못된 방향', vals[1]], ['모름·무응답', vals[2]]]])
        elif ('대법원장탄핵' not in seen and '대법원장탄핵' in header
              and '인용' in header and '기각' in header and len(nums) == 6
              and all(type(v) is int for v in nums[2:5])):
            vals = nums[2:5]
            if abs(sum(vals) - 100) <= 2:
                seen.add('대법원장탄핵')
                out.append(['조희대 대법원장 탄핵에 대한 의견', url,
                            [['인용·파면', vals[0]], ['기각·복귀', vals[1]], ['모름·무응답', vals[2]]], 'court'])
    return out


def read_realmeter_party(table, sample):
    labels = ['더불어민주당','국민의힘','조국혁신당','진보당','개혁신당','기타 정당','지지 정당 없음','잘 모름']
    markers = ('정당지지도','더불어','국민의힘','조국','진보당','개혁신당','기타','없음','모름','무당층')
    sample_pat = r'\((?:' + re.escape(f'{sample:,}') + '|' + str(sample) + r')\)'
    found = []
    for sheet in table.split('\f'):
        lines = [line.strip() for line in sheet.splitlines() if line.strip()]
        totals = [(i, line) for i, line in enumerate(lines)
                  if '전체' in re.sub(r'\s+', '', line) and re.search(sample_pat, line)]
        if len(totals) != 1:
            continue
        i, line = totals[0]
        header = re.sub(r'[\s\ufffd\u200b\ufeff]+', '', ''.join(lines[:i]))
        if not all(m in header for m in markers):
            continue
        nums = parse_numbers(line)
        if len(nums) == 11 and nums[:2] == [sample, sample]:
            vals, nonparty = nums[2:10], nums[10]
            if (min(vals) >= 0 and max(vals) <= 100
                    and abs(sum(vals) - 100) <= 0.31
                    and abs(vals[6] + vals[7] - nonparty) <= 0.11001):
                found.append(([[k, v] for k, v in zip(labels, vals)], nonparty))
    if len(found) != 1:
        raise ValueError('Realmeter party table missing or ambiguous')
    return found[0]


def related_series_for(row, page, polls):
    org, client, mode, frame = map(normalized, row[2:6])
    text = page.text.casefold()
    if mode not in ('무선ars', '무선전화면접') or '조사방법1' + mode + '100%' not in text:
        return None, None
    for parent in polls.get('separatePolls', []):
        # The weekly evaluation and registered party survey can arrive out of order.
        if (parent.get('id') == 'realmeter-asiae-weekly-ars' and not parent.get('relatedSurveys')
                and normalized(parent['agency']) == org and normalized(parent['client']) == client
                and mode == '무선ars' and 'rdd' in frame and '가상번호' not in frame):
            return parent, dict(agency=parent['agency'], client=parent['client'],
                                method='무선전화 RDD 자동응답(ARS) 100%', population=parent['population'],
                                regNo=0, release='', to='')
        for rel in parent.get('relatedSurveys', []):
            if normalized(rel['agency']) != org or normalized(rel['client']) != client:
                continue
            method = normalized(rel['method'])
            if (('ars' in mode) == ('ars' in method) and '100%' in method
                    and ('rdd' in frame) == ('rdd' in method)
                    and ('가상번호' in frame) == ('가상번호' in method)):
                return parent, rel
    return None, None


def early_party(parent, info, now):
    """Require the party survey's own metadata, not the weekly approval sample."""
    if not parent.get('trend') or parent['trend'][-1][0] != parent['release']:
        return None
    release = dt.date.fromisoformat(parent['release'])
    if (release-info['scheduled'].date()).days not in (0,1):
        return None
    # An earliest permitted time on Sunday can precede Monday's actual release.
    # Bind the article to the exact weekly publication day without moving the embargo.
    window = dict(info, scheduled=max(info['scheduled'],dt.datetime.combine(release,dt.time.min,KST)))
    src = parent['trend'][-1][4]
    if urlsplit(src).netloc not in ASIAE or not src.startswith('https://'):
        return None
    article = report_page(src)
    if not article or not released_on(article, window, now):
        return None
    s = re.sub(r'(?<=\d),(?=\d{3}명)', '', article.text)
    parts = re.split(r'정당지지도조사\(', s)
    if len(parts) != 2 or '리얼미터' not in parts[0] or '아시아경제' not in parts[0]:
        return None
    meta, _, section = parts[1].partition(')에따르면')
    if (not re.search(date_span_pattern(info['start'], info['end']) +
                      rf'.{{0,20}}전국(?:만)?18세이상유권자{info["sample"]}명', meta)
            or '무작위로생성한무선전화번호에자동응답' not in meta
            or '유선' in meta or len(meta) > 180
            or not re.search(r'응답률은?' + re.escape(str(info['rate'])) + '%', meta)
            or '±' + str(info['margin']) + '%' not in meta):
        return None
    section = re.split('지역별|연령별|세대별|일간집계', section[:650])[0]
    result = []
    for label in ['더불어민주당','국민의힘','조국혁신당','진보당','개혁신당','기타 정당','무당층']:
        name = '(?:더불어)?민주당' if label == '더불어민주당' else label.replace(' ', '')
        matches = re.findall(name + r'(?:지지율)?(?:은|는|이|가)?(?:지난주조사보다)?'
                             r'(?:\d+(?:\.\d+)?%(?:포인트|[pP])(?:오른|내린|늘어난|줄어든|상승한|하락한))?'
                             r'(\d{1,2}(?:\.\d+)?)%(?![pP포])', section)
        if len(matches) != 1:
            return None
        result.append([label, float(matches[0])])
    if abs(sum(v for _, v in result) - 100) > .31:
        return None
    return result, result[-1][1], src


def sync_related_survey(row, page, info, table, polls, now, parent, rel):
    if parent.get('id') != 'realmeter-asiae-weekly-ars':
        raise ValueError('unsupported related survey')
    day = info['scheduled'].date().isoformat()
    same = info['regNo'] == rel.get('regNo')
    delayed = (dt.date.fromisoformat(parent['release']) - info['scheduled'].date()).days == 1
    early = None
    if info['scheduled'] > now:
        return 'check-release'
    if not same and (table is None or delayed):
        if day != parent['release'] and not delayed:
            return 'older' if day < parent['release'] else 'check-release'
        early = early_party(parent, info, now)
        if not early:
            return 'check-source' if table is not None else 'check-release'
        day = parent['release']
    if table is None:
        if same:
            return 'national-only'
        party_rows, nonparty, url = early
    else:
        party_rows, nonparty = read_realmeter_party(table, info['sample'])
        if early and early[0] != party_rows[:6] + [['무당층',nonparty]]:
            raise ValueError('review required: related party totals differ')
        url = detail_url(row[0])
    note = f'무당층 {nonparty:g}%는 ‘지지 정당 없음’과 ‘잘 모름’을 합친 수치입니다.'
    if same:
        rel_day = rel.get('release')
        day_diff = abs((dt.date.fromisoformat(day) - dt.date.fromisoformat(rel_day)).days) if iso_date(rel_day) else 99
        if (info['register'] != rel.get('register') or info['sample'] != rel.get('sample')
                or info['start'] != rel.get('from') or info['end'] != rel.get('to')
                or day_diff > 1
                or any(rel.get(k) != info[k] for k in ('rate', 'margin'))):
            raise ValueError('review required: related survey metadata differs')
        prior = [q for q in rel.get('questions', []) if q[0] == '정당 지지도']
        if prior and prior[0][2] != party_rows:
            # Compare the six named rows and the PDF's published aggregate.
            # Never calculate either missing component by subtraction.
            aggregate = party_rows[:6] + [['무당층', nonparty]]
            if len(prior) != 1 or prior[0][2] != aggregate:
                raise ValueError('review required: related party totals differ')
            prior[0][:] = ['정당 지지도', url, party_rows, None, note]
            rel['reviewedOn'] = now.date().isoformat()
            polls['revision'] += 1
            return 'verified details added'
        return 'verified current record'
    if (day <= rel['release'] or info['scheduled'] > now or info['end'] <= rel['to']
            or not info['start'] <= info['end'] <= day or info['regNo'] <= rel['regNo']):
        raise ValueError('not a new related wave')
    if day < parent['release']:
        return 'older'
    if day != parent['release'] or info['start'] > parent['to'] or info['end'] < parent['from']:
        return 'check-source'
    for p in polls['records'] + polls.get('separatePolls', []):
        for item in [p, *p.get('relatedSurveys', [])]:
            if item.get('regNo') == info['regNo'] or item.get('register') == info['register']:
                raise ValueError('registration already in use')
    if table is None:
        note = '아시아경제 공표 기준입니다. ' + note
    rel.update({
        'release': day, 'from': info['start'], 'to': info['end'],
        'sample': info['sample'], 'rate': info['rate'], 'margin': info['margin'],
        'register': info['register'], 'regNo': info['regNo'],
        'reviewStatus': 'reviewed', 'reviewedOn': now.date().isoformat(),
        'questions': [['정당 지지도', url, party_rows, None, note]],
    })
    if not parent.get('relatedSurveys'):
        parent['relatedSurveys'] = [rel]
    polls['revision'] += 1
    return 'national-only' if table is None else 'new wave verified'


def parse_realmeter_weekly_article(article, parent, now):
    when = None
    for stamp in article.published:
        try:
            parsed = dt.datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if not parsed.tzinfo:
            parsed = parsed.replace(tzinfo=KST)
        if parsed <= now:
            when = parsed.astimezone(KST)
            break
    if not when:
        return None
    day = when.date()
    if day.isoformat() <= parent['release']:
        return None
    s = re.sub(r'(?<=\d),(?=\d{3}명)', '', article.text)
    s = re.sub(r"""['"‘’“”]""", '', s)
    if '리얼미터' not in s[:1800] or '아시아경제' not in s or not re.search(r'자동응답|ARS', s, re.I):
        return None
    samples = {int(m) for m in re.findall(r'전국.{0,30}?(?<!\d)(\d{4})명', s) if 2000 <= int(m) <= 3500}
    if len(samples) != 1:
        return None
    sample = samples.pop()
    rate_m = re.search(r'응답률.{0,12}?(\d{1,2}(?:\.\d+)?)%', s)
    margin_m = re.search(r'±(\d(?:\.\d+)?)%', s)
    if not rate_m or not margin_m:
        return None
    rate, margin = float(rate_m[1]), float(margin_m[1])
    if not (0 < rate <= 30 and 1.5 <= margin <= 2.5):
        return None
    span_hits = set()
    for m in re.finditer(r'(?:(\d{1,2})월)?(\d{1,2})일?(?:부터|[~∼-])(?:(\d{1,2})월)?(\d{1,2})일', s):
        m1, d1, m2, d2 = m.groups()
        end_month = int(m2) if m2 else (int(m1) if m1 else day.month)
        start_month = int(m1) if m1 else end_month
        end_year = day.year - (1 if end_month > day.month else 0)
        start_year = end_year - (1 if start_month > end_month else 0)
        try:
            sd = dt.date(start_year, start_month, int(d1))
            ed = dt.date(end_year, end_month, int(d2))
        except ValueError:
            continue
        if 3 <= (ed - sd).days <= 6 and parent['to'] < ed.isoformat() < day.isoformat():
            span_hits.add((sd.isoformat(), ed.isoformat()))
    if len(span_hits) != 1:
        return None
    start_iso, end_iso = span_hits.pop()
    number = r'(\d{1,2}(?:\.\d+)?|100)%(?![pP포])'
    results = set()
    # Some weekly releases quote the change before the actual percentage.
    # Exclude daily, regional and independent party paragraphs.
    move = (r'(?:(?:지난주|직전조사)?(?:\([^)]{1,18}\))?(?:주간집계)?(?:보다)?'
            r'(?:\d+(?:\.\d+)?%에서)?\d+(?:\.\d+)?%(?:포인트|[pP])(?:\([pP]\))?'
            r'(?:상승한|하락한|내린|오른|올라|떨어진))?')
    for hit in re.finditer(r'대통령(?:의)?(?:국정(?:운영|수행)?|직무|지지율)', s):
        part = s[hit.start():hit.end()+360]
        before = s[max(0, hit.start()-35):hit.start()]
        if re.search(r'일간집계|지역별|연령별|세대별|지지층|중도층|지난주|직전조사|지난조사', before.split('.')[-1]):
            continue
        if re.search(r'정당지지|지역별|연령별|세대별|지지층', part[:45]):
            continue
        match = re.match(
            r'대통령[^%]{0,32}?(?:긍정(?:적평가|평가|률)?|지지율|지지도)(?:는|은|가|이|:)?' + move + number +
            r'.{0,145}?부정(?:평가|률)?(?:는|은|가|이|:)?(?:\d+(?:\.\d+)?%에서)?' + move + number +
            r'.{0,100}?(?:잘모름|모름(?:[·/](?:무응답|유보))?|의견유보|무응답)(?:는|은|가|이|:)?' + number, part)
        if not match or re.search(r'정당지지|지역별|연령별|지지층|직전조사\(|일간집계', match[0]):
            continue
        levels = tuple(float(x) if '.' in x else int(x) for x in match.groups())
        if valid_levels(levels) and abs(sum(levels) - 100) <= .300001:
            results.add(levels)
    if len(results) != 1:
        return None
    levels = results.pop()
    detail = None
    dmatch = re.search(
        r'매우잘함.{0,12}?' + number + r'.{0,24}?잘하는편.{0,12}?' + number +
        r'.{0,40}?잘못하는편.{0,12}?' + number + r'.{0,24}?매우잘못함.{0,12}?' + number, s)
    if dmatch:
        a, c, d, e = (float(x) if '.' in x else int(x) for x in dmatch.groups())
        if abs(a + c - levels[0]) <= 0.11001 and abs(d + e - levels[1]) <= 0.11001:
            detail = (a, c, d, e, levels[2])
    return dict(release=day.isoformat(), start=start_iso, end=end_iso, sample=sample,
                rate=rate, margin=margin, levels=levels, detail=detail)


WEEKLY_FEEDS = (
    ('https://view.asiae.co.kr/rss/politics.htm', ASIAE),
    ('https://www.newsis.com/RSS/politics.xml', NEWSIS),
    ('https://www.realmeter.net/feed/', REALMETER),
)


def weekly_feed_links():
    for feed, allowed in WEEKLY_FEEDS:
        try:
            body = get(feed).decode('utf-8', 'replace')
        except (OSError, ValueError) as exc:
            print('Weekly feed unavailable:', feed, type(exc).__name__)
            continue
        count = 0
        for item in re.findall(r'<item\b.*?</item>', body, re.S | re.I):
            headline = re.search(r'<title[^>]*>(.*?)</title>', item, re.S | re.I)
            link = re.search(r'<link>\s*(?:<!\[CDATA\[)?(https?://[^<\]\s]+)', item, re.I)
            if not headline or not link:
                continue
            title = re.sub(r'\s+', '', unescape(headline[1]))
            if not (re.search(r'리얼미터|주간집계|주간동향', title) and
                    re.search(r'지지율|지지도|대통령|국정|긍정|주간집계|주간동향', title)):
                continue
            url = unescape(link[1]).replace('http://', 'https://', 1)
            if urlsplit(url).netloc in allowed:
                yield url
                count += 1
                if count == 4:
                    break
        print('Weekly feed candidates:', feed, count)


def chart_matches(data, parsed):
    """Check the newest column of the branded weekly chart, never derive unknown."""
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG']) as img:
        w, h = img.size
        if not (600 <= w <= 2400 and 1.64 <= w/h <= 1.70):
            return False
        def read(box, digits=False):
            region = img.crop(tuple(round(x * scale) for x, scale in zip(box, (w,h,w,h))))
            grey = ImageOps.autocontrast(region.convert('L'))
            buf = io.BytesIO()
            grey.resize((grey.width*5, grey.height*5)).save(buf, format='PNG')
            args = ['tesseract', 'stdin', 'stdout', '--psm', '6']
            if digits:
                args += ['-c', 'tessedit_char_whitelist=0123456789.%~']
            return subprocess.run(args, input=buf.getvalue(), capture_output=True,
                                  timeout=8, check=True).stdout.decode()
        foot = read((.007,.868,.989,.986))
        if ('REALMETER' not in foot.upper() or
                f"{parsed['sample']:,}".replace(',', '.') not in foot.replace(',', '.') or
                f"{parsed['rate']:g}%" not in foot or f"{parsed['margin']:g}%" not in foot):
            return False
        dates = read((.007,.868,.989,.986), True)
        if (parsed['start'].replace('-', '.') not in dates or
                parsed['end'][5:].replace('-', '.') not in dates or '100%' not in dates):
            return False
        vals = read((.643,.255,.710,.712), True).split()
        yes, no, _ = parsed['levels']
        return len(vals) == 2 and [float(v) for v in vals] == [no, yes]


def agency_graph(article, parsed):
    """Only an attributed Realmeter original with a matching chart qualifies."""
    day = parsed['release'].replace('-', '')
    for i, target in article.links:
        url = urljoin('https://www.newsis.com/', target)
        if not re.match(r'https://img1\.newsis\.com/\d{4}/\d\d/\d\d/NISI' + day + r'_\d+_web\.jpg(?:\?|$)', url):
            continue
        caption = re.sub(r'\s+', '', ''.join(article.parts[i:i+5]))[:220]
        if not re.search(r'대통령국정수행.{0,45}자료[=:]리얼미터제공', caption):
            continue
        try:
            if chart_matches(get(url), parsed):
                return True
        except (OSError, ValueError, ImportError, subprocess.SubprocessError) as exc:
            print('Weekly chart unavailable:', type(exc).__name__)
    return False


def weekly_candidates(polls, now=None):
    parent = next((p for p in polls.get('separatePolls', []) if p.get('id') == 'realmeter-asiae-weekly-ars'), None)
    now = now or dt.datetime.now(KST)
    if not parent or parent['release'] >= now.date().isoformat():
        return []
    items = news_items('news.json', 'pollCandidates')
    archive = Path('archive.json')
    if archive.exists():
        items += news_items('archive.json', 'articles')
    # During the weekly publication window, use the originals directly even
    # when the general news index contains only syndicated coverage.
    due = (now.date() - dt.date.fromisoformat(parent['release'])).days >= 6
    links = list(dict.fromkeys(weekly_feed_links())) if due else []
    for item in items:
        link = item.get('url', '')
        if not link.startswith('https://') or urlsplit(link).netloc not in ASIAE | REALMETER | NEWSIS:
            continue
        if not re.search(r'리얼미터|대통령.{0,20}(?:지지율|국정|긍정|부정)|국정수행', item.get('title', '')):
            continue
        if item.get('seendate') and item['seendate'][:8] < parent['release'].replace('-', ''):
            continue
        if link not in links:
            links.append(link)
    hosts = {urlsplit(u).netloc for u in links}
    if due and (not hosts & ASIAE or not hosts & (REALMETER | NEWSIS)):
        links += [u for u in desk_links(parent['id'], '리얼미터') if u not in links]
    # Reserve slots for both originals even if syndicated stories fill the feed.
    return [u for allowed, limit in ((ASIAE,6),(REALMETER,4),(NEWSIS,6))
            for u in [link for link in links if urlsplit(link).netloc in allowed][:limit]]


def sync_separate_weekly(polls, now, links=None):
    parent = next((p for p in polls.get('separatePolls', []) if p.get('id') == 'realmeter-asiae-weekly-ars'), None)
    if not parent:
        return False
    links = list(weekly_candidates(polls, now) if links is None else links)
    by_key = {}
    # Require the commissioning outlet plus the agency report or its verified chart.
    # The outlet may link directly to the agency's original report.
    for link in links:
        host = urlsplit(link).netloc
        if not link.startswith('https://') or host not in ASIAE | REALMETER | NEWSIS:
            continue
        article = report_page(link)
        if not article:
            continue
        if host in ASIAE:
            for _, target in article.links:
                if (target.startswith('https://') and urlsplit(target).netloc in REALMETER
                        and target not in links and len(links) < 16):
                    links.append(target)
        parsed = parse_realmeter_weekly_article(article, parent, now)
        if not parsed or not re.search('18세|성인', article.text):
            continue
        mobile = (re.search(r'무선.{0,12}100%|100%.{0,12}무선', article.text)
                  and re.search(r'RDD|무작위번호|무작위추출임의번호', article.text, re.I))
        if not mobile and not (host in ASIAE and '무작위로생성한무선전화번호에자동응답' in article.text
                               and '유선' not in article.text):
            continue
        if host in NEWSIS and not agency_graph(article, parsed):
            continue
        key = tuple(parsed[k] for k in ('release','start','end','sample','rate','margin','levels'))
        by_key.setdefault(key, []).append((host, link, parsed))
    if len(by_key) != 1:
        print('Weekly matching sample groups:', len(by_key), 'candidates:', len(links))
        return False
    entries = next(iter(by_key.values()))
    source = next((link for h, link, _ in entries if h in ASIAE), None)
    agency_src = next((link for h, link, _ in entries if h in REALMETER), None)
    if not agency_src:
        agency_src = next((link for h, link, _ in entries if h in NEWSIS), None)
    if not source or not agency_src:
        print('Realmeter weekly pending: require both agency and client originals')
        return False
    chosen = next(p for _, link, p in entries if link == source)
    agency = next(p for _, link, p in entries if link == agency_src)
    if chosen['detail'] != agency['detail']:
        chosen = dict(chosen, detail=None)
    yes, no, unknown = chosen['levels']
    day, start_iso, end_iso = chosen['release'], chosen['start'], chosen['end']
    label = start_iso[5:].replace('-', '.') + '~' + (
        end_iso[8:] if start_iso[:7] == end_iso[:7] else end_iso[5:].replace('-', '.'))
    questions = []
    if chosen.get('detail'):
        options = ['매우 잘함', '잘하는 편', '잘못하는 편', '매우 잘못함', '잘 모름']
        note = (f'{int(start_iso[5:7])}월 {int(start_iso[8:])}~{int(end_iso[8:])}일 전국 {chosen["sample"]:,}명 '
                f'주간 집계입니다. 앞의 두 응답을 합한 긍정은 {yes:g}%, 다음 두 응답을 합한 부정은 {no:g}%입니다.')
        questions.append(['이재명 대통령 국정수행 평가 · 세부 응답', source,
                          [list(x) for x in zip(options, chosen['detail'])], None, note])
    parent.update({
        'from': start_iso, 'to': end_iso, 'release': day,
        'sample': chosen['sample'], 'rate': chosen['rate'], 'margin': chosen['margin'],
        'unsure': unknown, 'reviewStatus': 'reviewed', 'reviewedOn': now.date().isoformat(),
        'districts': [], 'ages': [], 'questions': questions,
        'trend': parent['trend'][-15:] + [[day, label, yes, no, source]],
    })
    # Never carry last week's registration or questions into a new sample.
    for key in ('reportedRates', 'relatedSurveys', 'ageLabels', 'districtLabels', 'breakdownURL'):
        parent.pop(key, None)
    sources = parent.setdefault('agencySources', {})
    sources[day] = agency_src
    keep = {row[0] for row in parent['trend']}
    parent['agencySources'] = {k: v for k, v in sources.items() if k in keep}
    polls['revision'] += 1
    print('Realmeter weekly verified:', day, chosen['levels'])
    return True


def read_table(series, table, sample, groups):
    if series in ('zerotoone-kpinews-ars','researchwell-newdaily-ars'):
        return read_numbered_table(series, table, sample, groups)
    if series == 'ksoi-ars':
        return read_ksoi_table(table, sample, groups)
    if series in HANGIL_SERIES:
        return read_hangil_table(series, table, sample, groups)
    if series == 'nbs':
        return read_nbs_table(table, sample, groups)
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


def flower_sections(table, sample, question, columns):
    """Some Flower PDFs omit the title font in text mode. Require both cross-tabs."""
    pages = {}
    for sheet in table.split('\f'):
        lines = [s.strip() for s in sheet.splitlines() if s.strip()]
        for i, line in enumerate(lines):
            if not re.match(r'^전\s*체\s*\([\d,]+\)', line):
                continue
            header = re.sub(r'\s+', '', ''.join(lines[:i]))
            label = re.search(rf'{question}\.\(([12])\)',header)
            if not label or 'Base=전체조사' not in header or not all(t in header for t in columns):
                continue
            numbers = parse_numbers(line)
            if not numbers or numbers[0] != sample or numbers[-1] != sample or label[1] in pages:
                raise ValueError('unexpected Flower table')
            pages[label[1]] = numbers, lines[i+1:]
    if set(pages) != {'1','2'} or pages['1'][0] != pages['2'][0]:
        raise ValueError('unconfirmed Flower totals')
    return pages['1']


def flower_approval(series, table, sample, groups, info):
    cols = ['매우잘매우잘','잘하는잘하고가중값','잘하고못하는잘못하고못하고',
            '모름','사례수','ⓐⓑⓒⓓⓐ+ⓑⓒ+ⓓ']
    nums, lines = flower_sections(table, sample, 2, cols)
    parsed = unpack(series, nums, sample)
    # Check the date-labelled trend row independently of the two total rows.
    span = '~'.join(info[k][5:].replace('-','/') for k in ('start','end'))
    matches = []
    for page in table.split('\f'):
        compact = re.sub(r'\s+', '', page)
        if '2.(3)' not in compact or '잘하고' not in compact or 'ⓐ+ⓑⓒ+ⓓ' not in compact:
            continue
        for row in page.splitlines():
            match = re.search(r'\d+차\s*\('+re.escape(span)+r'\)\s*(.*)', row)
            if match:
                matches.append(parse_numbers(match[1]))
    if not parsed or matches != [nums[:-1]]:
        raise ValueError('Flower trend mismatch')
    detail = extract_groups(lines,series,groups)
    for key,rows in detail.items():
        rejected = [r[0] for r in rows if len(r)<4]
        if rejected:
            print('Incomplete registered cross-tab:', info.get('regNo'), key, rejected)
    return parsed[0], parsed[1], detail


def flower_party(table, sample, url, series):
    # Reject changes in column order. An unrecognized party table stays for review.
    unknown = '잘 모름' if series=='flower-ars' else '모름·무응답'
    try:
        nums, _ = flower_sections(table, sample, 1, [
            '그외지지가중값','조사더불어국민의조국개혁'+('잘' if series=='flower-ars' else '모름'),
            '진보당다른정당적용','완료민주당힘혁신당신당','정당없음','모름'])
    except ValueError:
        return []
    answers = nums[1:-1]
    labels = ['더불어민주당','국민의힘','조국혁신당','진보당','개혁신당','그 외 다른 정당','지지 정당 없음',unknown]
    if len(answers)!=8 or min(answers)<0 or max(answers)>100 or abs(sum(answers)-100)>.30001:
        return []
    return [['정당 지지도',url,[[k,v] for k,v in zip(labels,answers)]]]


def primary_sources(old, info, now, row, groups):
    """Each agency owns its release format. Do not mix results across adapters."""
    adapters = {
        'gallup': lambda: try_gallup_primary(info, now, groups),
        'nbs': lambda: try_nbs_primary(info, now, row, groups),
        'ksoi-ars': lambda: try_ksoi_primary(info, now, groups),
    }
    adapter = adapters.get(old['id'])
    return adapter() if adapter else None


# Only wording variants observed for the same ordered five response categories.
# No sorting, fuzzy matching, rounding, or merging of answer percentages.
_APPROVAL_LABELS = (
    {'매우잘함', '매우잘하고있다', '아주잘하고있다'},
    {'잘하는편', '잘하는편이다', '잘하고있는편이다', '다소잘하고있다'},
    {'잘못하는편', '잘못하는편이다', '잘못하고있는편이다', '다소잘못하고있다'},
    {'매우잘못함', '매우잘못하고있다', '아주잘못하고있다'},
    {'모름·무응답', '모름', '잘모름', '잘모르겠다'},
)


def same_approval_detail(prior, parsed):
    if len(prior) != 5 or len(parsed) != 5:
        return False
    for a, b, labels in zip(prior, parsed, _APPROVAL_LABELS):
        if len(a) != 2 or len(b) != 2 or a[1] != b[1]:
            return False
        if any(''.join(label.split()) not in labels for label in (a[0], b[0])):
            return False
    return True


def sync_record(row, page, info, table, polls, now, old):
    counts = sample_groups(page,info['sample'])
    flower = old['id'] in ('flower-ars','flower-cati')
    if flower and 'Base=전체' in re.sub(r'\s+', '', table):
        levels, detail, groups = flower_approval(old['id'], table, info['sample'], counts, info)
    else:
        levels, detail, groups = read_table(old['id'], table, info['sample'], counts)
    same = info['regNo'] == old['regNo']
    if isinstance(table, ScannedTable):
        if same:
            if list(levels) != [*old['trend'][-1][2:4], old['unsure']]:
                raise ValueError('review required: OCR conflict')
            return 'national-only'
        report = early_result(old, info, now)
        if not report or report[0] != levels:
            raise ValueError('review required: unconfirmed OCR')
        publish(polls, old, info, now, levels, report[1], {}, [])
        return 'national-only'
    url = detail_url(row[0])
    questions = []
    if detail:
        options = ['매우 잘함','잘하는 편','잘못하는 편','매우 잘못함','모름·무응답']
        questions.append(['대통령 국정수행 평가 세부 응답', url, [list(x) for x in zip(options,detail)]])
    if old['id'] in ('zerotoone-kpinews-ars', 'researchwell-newdaily-ars') and questions:
        questions[0][2][-1][0] = '잘 모르겠다'
    if old['id'] in HANGIL_SERIES:
        if questions:
            questions[0][2][-1][0] = '잘 모름'
        questions.extend(hangil_party(table, info['sample'], url))
    if old['id'] == 'nbs':
        questions.extend(nbs_party(table, info['sample'], url))
        questions.extend(nbs_issues(table, info['sample'], url))
    if old['id']=='ksoi-ars':
        questions.extend(ksoi_question_rows(table,info['sample'],url))
    if flower and old['id']=='flower-ars' and questions:
        questions[0][2][-1][0] = '잘 모름'
    if same:
        if (info['register'] != old['register'] or info['sample'] != old['sample'] or
                info['start'] != old['from'] or info['end'] != old['to'] or
                info['scheduled'].date().isoformat() != old['release'] or
                any(old[k] != info[k] for k in ['rate','margin']) or
                list(levels) != [*old['trend'][-1][2:4],old['unsure']]):
            raise ValueError('review required: published data differs')
        prior = [q for q in old['questions'] if re.search('대통령.*(직무|국정).*세부', q[0])]
        if prior and detail and (len(prior) != 1 or not same_approval_detail(prior[0][2], questions[0][2])):
            raise ValueError('review required: response breakdown differs')
        if flower:
            questions.extend(flower_party(table, info['sample'], url, old['id']))
        updates = support.merge_groups(old, groups)
        additions = []
        for q in questions:
            if prior and re.search('대통령.*(직무|국정).*세부', q[0]):
                continue
            if not any(existing[0] == q[0] for existing in old['questions']):
                additions.append(q)
        if updates or additions:
            old.update(updates)
            if additions:
                old['questions'].extend(additions)
            old['reviewedOn'] = now.date().isoformat()
            polls['revision'] += 1
            return 'verified details added'
        return 'verified current record'
    if flower:
        questions.extend(flower_party(table, info['sample'], url, old['id']))
    source = coverage(old,info,levels)
    if not source and old['id']=='ksoi-ars':
        primary = try_ksoi_primary(info, now, counts)
        if primary and primary[0] == levels:
            source = primary[1]
            questions.extend(q for q in primary[3] if not any(oldq[0]==q[0] for oldq in questions))
    if not source and old['id']=='gallup':
        primary = try_gallup_primary(info, now, counts)
        if primary and primary[0] == levels:
            source = primary[1]
    if not source:
        early = early_result(old, info, now)
        if early and early[0] == levels:
            source = early[1]
    if not source:
        # Official NESDC result PDF is already public, past scheduled release, and verified.
        source = url
    publish(polls,old,info,now,levels,source,groups,questions)
    return 'new wave verified'


def followup_delay(scheduled, status, now):
    """Bridge gaps between cron runs near release and delayed table availability."""
    if status not in ('check-release', 'check-source', 'national-only'):
        return None
    windows = (24, 48) if status == 'national-only' else (0, 24, 48)
    for hours in windows:
        seconds = (scheduled + dt.timedelta(hours=hours) - now).total_seconds()
        if -3600 < seconds <= 900:
            # Wake at the release boundary or at most five minutes later.
            return min(300, max(15, int(seconds) + 5)) if seconds > 0 else 300
    return None


def main():
    now = dt.datetime.now(KST)
    polls = json.loads(POLL_FILE.read_text())
    revision = polls['revision']
    trigger = os.environ.get('TRIGGER','')
    audit = not trigger or trigger == '35 18 * * *'
    quick = trigger.startswith(('5,', '5 ')) or trigger == 'news'
    days = 14 if audit else 5 if quick else 7
    rows = list(scan(now, days))
    print('National registrations:', len(rows), 'window:', days)
    known = {str(p['regNo']) for p in polls['records']}
    known.update(str(q['regNo']) for p in polls.get('separatePolls', [])
                 for q in p.get('relatedSurveys', []) if q.get('regNo'))
    path = Path('poll-review.json')
    previous = json.loads(path.read_text()) if path.exists() else {}
    # Keep unresolved recent registrations if an index temporarily loses a row.
    cutoff = (now.date() - dt.timedelta(days=14)).isoformat()
    queue = {n: v for n,v in previous.items() if v.get('registered','') >= cutoff}
    indexed = support.records_by_number(polls)
    jobs = []
    for row in rows:
        key, num = row[:2]
        prior = previous.get(num,{})
        previous_status = prior.get('status')
        already = indexed.get(num)
        incomplete = bool(already and support.missing_fields(already, '정당지지도' in normalized(row[6])))
        pending = (previous_status in ('check-release','check-source','national-only')
                   or prior.get('register') != int(key) or not previous_status
                   or (incomplete and not quick))
        if not audit and num in known and not pending:
            continue
        if (quick and previous.get(num,{}).get('register') == int(key)
                and previous[num].get('status') in ('older', 'separate-or-other') and not pending):
            continue  # Pending publications remain eligible on every pass.
        jobs.append(row)
    try:
        links = weekly_candidates(polls, now)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print('Weekly candidates unavailable:', type(exc).__name__)
        links = []
    if not jobs and not links:
        if queue != previous:
            path.write_text(json.dumps(queue, ensure_ascii=False, sort_keys=True, indent=2)+'\n')
        print('No changes.')
        return
    if restricted(now):
        raise RuntimeError('Check recent disclosure restrictions before publication')
    try:
        if links:
            sync_separate_weekly(polls, now, links)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print('Realmeter weekly pending:', type(exc).__name__, str(exc)[:60])
    checked = 0
    checks = []
    for row in jobs:
        key, num = row[:2]
        url = detail_url(key)
        status = 'check-source'
        reason = ''
        info = None
        old = parent = None
        table = None
        snapshot = polls['revision']
        try:
            page = Page(support.readable(get, url, lambda body: '등록글번호' in Page(body).text
                                         and '전체응답률' in Page(body).text))
            info = metadata(row, page)
            checked += 1
            old = series_for(row, page, polls)
            if not old:
                parent, rel = related_series_for(row, page, polls)
                if parent and rel:
                    if info['regNo'] < rel['regNo']:
                        status = 'older'
                    elif not public_registration(info, page, now):
                        status = 'check-release'
                    else:
                        table = registered_table(page, url, row, info, now) if has_result(page) else None
                        if isinstance(table, ScannedTable):
                            raise ValueError('review required: party scan')
                        status = sync_related_survey(row, page, info, table, polls, now, parent, rel)
                elif num not in known and (not public_registration(info, page, now) or not has_result(page)):
                    status = 'check-release'
                else:
                    status = 'separate-or-other'
            elif info['regNo'] < old['regNo']:
                status = 'older'
            elif not public_registration(info, page, now):
                status = 'check-release'
            elif not has_result(page):
                status = 'check-release'
                if info['regNo'] == old['regNo']:
                    status = 'national-only'
                    if (old['id'] in ('ksoi-ars', 'gallup', 'nbs')
                            and (not old.get('ages') or not old.get('districts') or not old.get('questions'))):
                        counts = sample_groups(page, info['sample'])
                        primary = primary_sources(old, info, now, row, counts)
                        if primary and list(primary[0]) == [*old['trend'][-1][2:4], old['unsure']]:
                            _levels, _source, groups, questions = primary
                            updates = support.merge_groups(old, groups)
                            additions = [q for q in questions if not any(e[0] == q[0] for e in old.get('questions', []))]
                            if updates or additions:
                                old.update(updates)
                                if additions:
                                    old.setdefault('questions', []).extend(additions)
                                old['reviewedOn'] = now.date().isoformat()
                                polls['revision'] += 1
                else:
                    primary = None
                    if old['id'] in ('ksoi-ars', 'gallup', 'nbs'):
                        primary = primary_sources(old, info, now, row, sample_groups(page, info['sample']))
                    if primary:
                        levels, source, groups, questions = primary
                        publish(polls, old, info, now, levels, source, groups, questions)
                        if old['id'] in ('ksoi-ars', 'gallup'):
                            next(o for o in polls['records'] if o['id']==old['id'])['breakdownURL'] = source
                        status = 'national-only'
                        early = None
                    else:
                        early = early_result(old, info, now)
                    if early:
                        levels, source = early
                        publish(polls, old, info, now, levels, source, {}, [])
                        status = 'national-only'
            else:
                table = registered_table(page, url, row, info, now)
                status = sync_record(row,page,info,table,polls,now,old)
        except (ValueError, OSError, subprocess.SubprocessError, KeyError, IndexError, TypeError, zipfile.BadZipFile) as exc:
            status = 'check-source'
            reason = ('source-conflict' if 'differ' in str(exc) or 'conflict' in str(exc)
                      else 'ocr-review' if 'OCR' in str(exc) or 'scan' in str(exc)
                      else 'source-unavailable' if isinstance(exc, OSError) or str(exc)=='public page unavailable'
                      else 'format-review')
            print('Hold', num, type(exc).__name__, str(exc)[:60])
        if info:
            checks.append((info['scheduled'], status))
            if status in ('check-release', 'check-source') and now - info['scheduled'] > dt.timedelta(hours=30):
                print(f'::warning::Poll {num} ({row[2]}) still {status} >30h after scheduled release {info["scheduled"].isoformat()}')
        print(num, status)
        entry = {'register':int(key),'registered':row[7],'status':status,
                 'agency':row[2][:80], 'method':row[4][:60]}
        prior = previous.get(num,{})
        if prior.get('register') == int(key):
            for field in ('scheduled','series','firstAddedBy'):
                if prior.get(field):
                    entry[field] = prior[field]
        if info:
            entry['scheduled'] = info['scheduled'].isoformat()
            if old or parent:
                entry['series'] = (old or parent)['id']
            if not reason:
                if info['scheduled'] > now:
                    reason = 'before-release'
                elif not public_registration(info,page,now):
                    reason = 'restricted-or-ineligible'
                elif isinstance(table, ScannedTable):
                    reason = 'ocr-review'
                elif status in ('check-release','national-only'):
                    reason = 'awaiting-table' if status == 'national-only' else 'awaiting-public-source'
                elif status == 'check-source':
                    reason = 'unmatched-sample'
                elif status == 'separate-or-other':
                    reason = 'other-survey'
        if reason:
            entry['reason'] = reason
        if polls['revision'] != snapshot and num not in known:
            entry['firstAddedBy'] = 'python'
        queue[num] = entry
    if jobs and not checked:
        # Keep an explicit retry entry for every failed detail, including the
        # first registration after a quiet period. Do not lose a verified weekly.
        print('::warning::Registry details unavailable. Retaining pending registrations.')
    if polls['revision'] != revision:
        polls['revision'] = revision + 1
        POLL_FILE.write_text(json.dumps(polls,ensure_ascii=False,indent=2)+'\n')
        print('New revision:', polls['revision'])
    final = support.records_by_number(polls)
    by_number = {r[1]: r for r in rows}
    by_series = {r['id']:r for r in final.values() if r.get('id')}
    for number, entry in queue.items():
        # A new publication can supersede a previously verified row in the
        # same run, after the job list has already been selected.
        current = by_series.get(entry.get('series'))
        if current and current['regNo'] > int(number) and number not in final:
            entry['status'] = 'older'
            entry.pop('reason', None)
        if entry['status'] in ('older', 'separate-or-other'):
            entry.pop('missing', None)
            continue
        record = final.get(number)
        if record and record.get('register') != entry['register']:
            record = None
        listing = by_number.get(number)
        expected = ('정당지지도' in normalized(listing[6])) if listing else 'party' in entry.get('missing',[])
        missing = support.missing_fields(record,expected)
        if missing:
            entry['missing'] = missing
        else:
            entry.pop('missing', None)
    if queue != previous:
        path.write_text(json.dumps(queue,ensure_ascii=False,sort_keys=True,indent=2)+'\n')

    # Never postpone publication of newly verified results for another survey.
    if polls['revision'] == revision:
        finished = dt.datetime.now(KST)
        delays = [followup_delay(when, status, finished) for when, status in checks]
        if any(queue[r[1]].get('reason') == 'source-unavailable' for r in jobs) or (jobs and not checked):
            delays.append(90)
        return min((d for d in delays if d is not None), default=None)


if __name__ == '__main__':
    delay = main()
    if delay and os.environ.get('POLL_RETRY_FILE'):
        Path(os.environ['POLL_RETRY_FILE']).write_text(str(delay))
