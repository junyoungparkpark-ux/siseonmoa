"""Bounded fallbacks for public survey pages and scanned NESDC tables."""
import os
import re
import shutil
import subprocess
import time
from functools import lru_cache
from urllib.parse import urlsplit
from urllib.error import HTTPError

BROWSER_HOSTS = {
    'www.nesdc.go.kr','www.gallup.co.kr','ksoi.org','www.ksoi.org','nbsurvey.kr',
    'm.businesspost.co.kr','www.businesspost.co.kr','view.asiae.co.kr','www.asiae.co.kr',
    'm.asiae.co.kr','asiae.co.kr','www.realmeter.net','realmeter.net',
    'www.newsis.com','nwww.newsis.com','m.newsis.com','files.newsis.com',
}
# Dedicated public publication desks, keyed by exact series and survey method.
DESKS = {
    'flower-cati': ('m.businesspost.co.kr', 'www.mindlenews.com'),
    'flower-ars': ('www.mindlenews.com', 'm.businesspost.co.kr'),
    'zerotoone-kpinews-ars': ('kpinews.kr', 'www.kpinews.kr'),
    'mediatomato-newstomato-ars': ('www.newstomato.com',),
    'kir-newscj-ars': ('www.newscj.com',),
    'jowon': ('www.straightnews.co.kr',),
    'hangil': ('www.kukinews.com',),
    'fair': ('www.pennmike.com',),
    'every': ('www.everynews.co.kr',),
    'researchwell-newdaily-ars': ('www.newdaily.co.kr',),
    'hangil-kna25-polynews-mixed-ars': ('www.polinews.co.kr',),
    'realmeter-asiae-weekly-ars': ('view.asiae.co.kr','www.asiae.co.kr','www.realmeter.net','www.newsis.com'),
}
BROWSER_HOSTS.update(host for hosts in DESKS.values() for host in hosts)

MAX_BYTES = 8_000_000
_budget = {'browser': 8, 'ocr': 2}


def launch(pw):
    path = os.environ.get('POLL_CHROME') or shutil.which('google-chrome')
    return pw.chromium.launch(executable_path=path or None, headless=True, timeout=15000)


def same_origin(url, base):
    target, source = urlsplit(url), urlsplit(base)
    return (target.scheme == source.scheme and target.netloc == source.netloc
            and target.netloc in BROWSER_HOSTS
            and (target.scheme == 'https' or (target.scheme == 'http' and target.netloc == 'nbsurvey.kr')))


def allowed_request(request, base):
    return (same_origin(request.url, base) and request.method in {'GET','HEAD'}
            and request.resource_type in {'document','script','xhr','fetch','stylesheet'})


@lru_cache(maxsize=16)
def rendered(url, attachment=''):
    """Read public HTML or a known result download in a fresh, isolated session."""
    if (os.environ.get('POLL_BROWSER') != '1' or not same_origin(url, url)
            or not _budget['browser']):
        return None
    if attachment and (not same_origin(attachment, url) or
                       urlsplit(attachment).netloc != 'www.nesdc.go.kr' or
                       urlsplit(attachment).path != '/portal/cmm/fms/FileDown.do'):
        return None
    _budget['browser'] -= 1
    host = urlsplit(url).netloc
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = launch(pw)
            try:
                ctx = browser.new_context(service_workers='block', accept_downloads=False,
                                          locale='ko-KR', timezone_id='Asia/Seoul')
                ctx.route('**/*', lambda route: route.continue_() if allowed_request(route.request, url)
                          else route.abort())
                page = ctx.new_page()
                response = page.goto(url, wait_until='domcontentloaded', timeout=12000)
                if not response or not response.ok or not same_origin(page.url, url):
                    return None
                page.wait_for_timeout(1500)
                if attachment:
                    # Only the exact attachment identified by the registry parser.
                    pdf = ctx.request.get(attachment, headers={'Referer':url}, max_redirects=0, timeout=10000)
                    if not pdf.ok or int(pdf.headers.get('content-length','0')) > MAX_BYTES:
                        return None
                    data = pdf.body()
                    return data if len(data) <= MAX_BYTES and data.startswith(b'%PDF-') else None
                html = page.content()
                if len(html.encode()) > MAX_BYTES or not same_origin(page.url, url):
                    return None
                print('Browser fallback:', host)
                return html
            finally:
                browser.close()
    except Exception as exc:
        print('Browser unavailable:', host, type(exc).__name__)
    return None


def readable(fetch, url, marker, encoding='utf-8', referer=None):
    """Preserve the ordinary response if the browser does not improve it."""
    try:
        data = fetch(url, referer) if referer else fetch(url)
        text = data.decode(encoding, 'replace')
    except HTTPError as exc:
        if exc.code < 500:
            raise
        text = ''
    except OSError:
        text = ''
    if not marker(text):
        candidate = rendered(url)
        if candidate and marker(candidate):
            return candidate
    if not text:
        raise ValueError('public page unavailable')
    return text


def ocr_pdf(data):
    """OCR is a lead only. Require independent, explicit national percentages."""
    if not _budget['ocr'] or not data.startswith(b'%PDF-') or len(data) > MAX_BYTES:
        raise ValueError('OCR unavailable')
    _budget['ocr'] -= 1
    deadline = time.monotonic() + 80
    pages = []
    for page in range(1, 17):
        if time.monotonic() >= deadline:
            break
        image = subprocess.run(['pdftoppm','-f',str(page),'-l',str(page),'-singlefile',
                                '-scale-to','2200','-gray','-'], input=data,
                               timeout=10, capture_output=True)
        if image.returncode or not image.stdout:
            break
        if len(image.stdout) > 8_000_000:
            raise ValueError('oversized OCR image')
        result = subprocess.run(['tesseract','stdin','stdout','-l','kor+eng',
                                 '--psm','6','-c','preserve_interword_spaces=1'],
                                input=image.stdout, timeout=14, capture_output=True, check=True)
        pages.append(result.stdout.decode())
    if not pages:
        raise ValueError('unreadable scan')
    print('OCR scanned pages:',len(pages))
    return '\f'.join(pages)


def records_by_number(data):
    result = {}
    for parent in data['records'] + data.get('separatePolls', []):
        for record in [parent, *parent.get('relatedSurveys', [])]:
            if record.get('regNo'):
                result[str(record['regNo'])] = record
    return result


def missing_fields(record, party_expected=False):
    if not record:
        return ['national']
    missing = []
    if 'trend' in record:
        for key in ('ages','districts'):
            rows = record.get(key, [])
            if not rows or any(len(row) < 3 or None in row[1:] for row in rows):
                missing.append(key)
    if not record.get('questions'):
        missing.append('questions')
    elif party_expected and not any('정당' in q[0] for q in record['questions']):
        # A breakdown of presidential approval alone does not cover party support.
        missing.append('party')
    return missing


# Legacy records omit labels only for the two default layouts in index.html.
DEFAULT_GROUP_LABELS = {
    'ages': ['18~29세', '30대', '40대', '50대', '60대', '70세 이상'],
    'districts': ['서울', '경기·인천', '대전·세종·충청', '광주·전라', '대구·경북', '부산·울산·경남', '강원·제주'],
}


def merge_groups(old, groups):
    """Fill only documented cells of the same sample, even on a partial table."""
    updates = {}
    for key, labels in [('ages','ageLabels'),('districts','districtLabels')]:
        rows = groups.get(key, [])
        if not rows or any(len(r) not in (2,4) for r in rows):
            continue
        names = [r[0] for r in rows]
        new = [list(r[1:]) for r in rows]
        prior = old.get(key, [])
        if len(set(names)) != len(names):
            continue
        if prior:
            # Registry removes spaces in labels such as '70세 이상'.
            # Keep the display labels and require identical order and counts.
            compact = lambda values: [re.sub(r'\s+', '', x).replace('∼','~') for x in values]
            display = old.get(labels, DEFAULT_GROUP_LABELS[key])
            if (len(prior) != len(new) or compact(display) != compact(names)
                    or len(set(compact(names))) != len(names)):
                continue
            names = display
            for i,(a,b) in enumerate(zip(prior,new)):
                if any(x is not None and y is not None and x != y for x,y in zip(a,b)):
                    raise ValueError('review required: partial breakdown differs')
                if len(b) == 1:
                    new[i] = a
                elif len(a) == 3:
                    new[i] = [v if v is not None else a[j] for j,v in enumerate(b)]
        elif old.get('reportedRates',{}).get(key):
            continue  # Do not shadow separately sourced rates without reconciling them.
        if new == prior or not any(len(r)==3 and any(v is not None for v in r[1:]) for r in new):
            continue
        if sum(r[0] for r in new) != old['sample']:
            raise ValueError('review required: breakdown counts differ')
        updates[key], updates[labels] = new, names
    return updates
